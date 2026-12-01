from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .engine import (
    Simulation,
    compare_ledgers,
    ledger_digest,
    replay,
)
from .errors import BusinessError, make_error
from .loader import (
    EventSpec,
    ProjectSpec,
    canonical_json,
    load_project,
    normalize_event,
    payload_checksum,
)
from .storage import Storage


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PROJECT_FILE = ROOT / "data" / "project.json"

storage = Storage()
LOCK = threading.RLock()


def _load_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BusinessError(
            make_error(
                "PROJECT_FILE_NOT_FOUND",
                f"project file not found: {path}",
                "project_path",
                details={"path": str(path)},
            ),
            status_code=404,
        ) from exc
    except json.JSONDecodeError as exc:
        raise BusinessError(
            make_error(
                "PROJECT_JSON_INVALID",
                f"invalid JSON in {path}: {exc.msg}",
                "project_path",
                details={"path": str(path), "line": exc.lineno, "column": exc.colno},
            ),
            status_code=422,
        ) from exc


def _project_from_path(path: Path) -> dict[str, Any]:
    if path.is_dir():
        project_file = path / "project.json"
        if project_file.exists():
            return _load_file(project_file)
        merged: dict[str, Any] = {}
        for field_name in ("stations", "links", "groups", "events"):
            file_path = path / f"{field_name}.json"
            if not file_path.exists():
                raise BusinessError(
                    make_error(
                        "PROJECT_FILE_NOT_FOUND",
                        f"missing project file: {file_path}",
                        "source_dir",
                        details={"path": str(file_path)},
                    ),
                    status_code=404,
                )
            merged[field_name] = _load_file(file_path)
        return merged
    return _load_file(path)


def _extract_payload(body: dict[str, Any] | None) -> tuple[dict[str, Any], str | None]:
    body = body or {}
    provided_id = body.get("project_id")
    if isinstance(body.get("project"), dict):
        return body["project"], provided_id
    if isinstance(body.get("project_data"), dict):
        return body["project_data"], provided_id
    if isinstance(body.get("data"), dict):
        return body["data"], provided_id
    if any(
        key in body
        for key in (
            "stations",
            "sites",
            "nodes",
            "links",
            "relay_links",
            "edges",
            "groups",
            "observations",
            "events",
            "topology",
            "network",
        )
    ):
        return {
            key: value for key, value in body.items() if key != "reset"
        }, provided_id
    path_value = (
        body.get("project_path")
        or body.get("path")
        or body.get("file")
        or body.get("source_dir")
        or body.get("data_dir")
        or body.get("source")
    )
    if path_value:
        path = Path(str(path_value))
        if not path.is_absolute():
            path = ROOT / path
        return _project_from_path(path), provided_id
    if DEFAULT_PROJECT_FILE.exists():
        return _load_file(DEFAULT_PROJECT_FILE), provided_id
    raise BusinessError(
        make_error(
            "PROJECT_SOURCE_REQUIRED",
            "provide project data or a project_path/source_dir",
            "project",
        )
    )


def _project_summary(project: ProjectSpec) -> dict[str, Any]:
    return {
        "project_id": project.project_id,
        "station_count": len(project.stations),
        "link_count": len(project.links),
        "group_count": len(project.groups),
        "event_count": len(project.events),
        "directed": project.directed,
    }


def _ledger_response(
    project_id: str,
    ledger: dict[str, Any],
    *,
    step: int | None = None,
    finalized: bool | None = None,
) -> dict[str, Any]:
    response = {
        "ok": True,
        "project_id": project_id,
        "step": step if step is not None else ledger.get("event_count"),
        "ledger_digest": ledger_digest(ledger),
        "ledger": ledger,
    }
    for key in (
        "logical_time",
        "finalized",
        "event_count",
        "groups",
        "links",
        "stations",
        "deferred",
        "unreachable",
        "summary",
        "policy",
    ):
        if key in ledger:
            response[key] = ledger[key]
    if finalized is not None:
        response["finalized"] = finalized
    return response


def _restore_simulation(row: dict[str, Any]) -> Simulation:
    project = load_project(row["project"], provided_project_id=row["project_id"])
    simulation = Simulation(project)
    for event in row["applied_events"]:
        simulation.advance_event(event)
    if row["finalized"]:
        simulation.finalize()
    return simulation


def _event_identity(event: dict[str, Any]) -> str:
    return str(event.get("id") or event.get("event_id") or "")


def _event_dict(event: EventSpec) -> dict[str, Any]:
    return event.to_dict()


def _normalize_event_items(
    items: Any,
    project: ProjectSpec,
) -> list[EventSpec]:
    if items is None:
        return []
    if isinstance(items, dict) and "items" in items:
        items = items["items"]
    if isinstance(items, dict):
        expanded = []
        for key, value in items.items():
            if not isinstance(value, dict):
                continue
            event = dict(value)
            event.setdefault("id", key)
            expanded.append(event)
        items = expanded
    if not isinstance(items, list):
        raise BusinessError(
            make_error(
                "EVENTS_INVALID",
                "events must be a list",
                "events",
            )
        )
    known_links = {link.id for link in project.links}
    events: list[EventSpec] = []
    errors: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            errors.append(
                make_error(
                    "EVENT_INVALID",
                    "event must be an object",
                    f"events[{index}]",
                )
            )
            continue
        event, event_errors = normalize_event(
            item,
            f"events[{index}]",
            known_links=known_links,
            index=index,
        )
        errors.extend(event_errors)
        if event is None:
            continue
        if event.id in seen:
            errors.append(
                make_error(
                    "DUPLICATE_EVENT_ID",
                    f"duplicate event id {event.id}",
                    f"events[{index}].id",
                    details={"event_id": event.id},
                )
            )
            continue
        seen.add(event.id)
        events.append(event)
    if errors:
        raise BusinessError(errors)
    events.sort(key=lambda event: (event.time, event.index))
    return events


def _timeline_specs(project: ProjectSpec, row: dict[str, Any]) -> list[EventSpec]:
    return _normalize_event_items(row["timeline"], project)


def _select_events(
    body: dict[str, Any],
    project: ProjectSpec,
    row: dict[str, Any],
) -> tuple[list[EventSpec], list[EventSpec], list[str], int]:
    applied_by_id = {
        _event_identity(event): event for event in row["applied_events"]
    }
    applied_keys = set(applied_by_id)
    skipped: list[str] = []

    if "events" in body:
        requested = _normalize_event_items(body.get("events"), project)
        selected: list[EventSpec] = []
        for event in requested:
            event_dict = _event_dict(event)
            previous = applied_by_id.get(event.id)
            if previous is not None:
                if canonical_json(previous) != canonical_json(event_dict):
                    raise BusinessError(
                        make_error(
                            "EVENT_ID_REUSED",
                            f"event id {event.id} was already applied with different content",
                            "events.id",
                            details={"event_id": event.id},
                        ),
                        status_code=409,
                    )
                skipped.append(event.id)
                continue
            selected.append(event)
        timeline = _timeline_specs(project, row)
        requested_ids = {event.id for event in selected} | applied_keys | set(skipped)
        remaining = [event for event in timeline if event.id not in requested_ids]
        return selected, timeline, skipped, len(remaining)

    timeline = _timeline_specs(project, row)
    remaining = [event for event in timeline if event.id not in applied_keys]
    event_id = body.get("event_id")
    if event_id is not None:
        remaining = [event for event in remaining if event.id == str(event_id)]
    until_time = body.get("until_time", body.get("to_time"))
    if until_time is not None:
        remaining = [
            event for event in remaining if float(event.time) <= float(until_time)
        ]
    count = body.get("count")
    if count is None:
        count = body.get("limit")
    if count is not None:
        count = int(count)
        if count < 0:
            raise BusinessError(
                make_error(
                    "ADVANCE_COUNT_INVALID",
                    "advance count must be non-negative",
                    "count",
                )
            )
        remaining = remaining[:count]
    return remaining, timeline, skipped, len(
        [
            event
            for event in timeline
            if event.id not in applied_keys
            and event.id not in {item.id for item in remaining}
        ]
    )


def _do_load(body: dict[str, Any] | None) -> dict[str, Any]:
    raw_project, body_project_id = _extract_payload(body)
    provided_id = (
        body_project_id
        or (body or {}).get("project_id")
        or raw_project.get("project_id")
    )
    project = load_project(raw_project, provided_project_id=provided_id)
    checksum = payload_checksum(project.to_dict())
    reset = bool((body or {}).get("reset", False))
    with LOCK:
        existing = storage.get_project_row(project.project_id)
        if existing is not None and not reset:
            if existing["checksum"] != checksum:
                raise BusinessError(
                    make_error(
                        "PROJECT_ID_CONFLICT",
                        f"project id {project.project_id} already exists with different data",
                        "project_id",
                        details={"project_id": project.project_id},
                    ),
                    status_code=409,
                )
            return {
                "ok": True,
                "project_id": project.project_id,
                "status": "already_loaded",
                "checksum": checksum,
                "summary": _project_summary(project),
                "ledger_digest": existing["ledger_digest"],
                "ledger": existing["ledger"],
            }
        if existing is not None:
            storage.delete_project(project.project_id)
        simulation = Simulation(project)
        storage.create_project(project, checksum=checksum, simulation=simulation)
        ledger = simulation.ledger()
        return {
            "ok": True,
            "project_id": project.project_id,
            "status": "loaded",
            "checksum": checksum,
            "summary": _project_summary(project),
            "finalized": simulation.finalized,
            "ledger_digest": ledger_digest(ledger),
            "ledger": ledger,
        }


def _do_advance(project_id: str, body: dict[str, Any] | None) -> dict[str, Any]:
    body = body or {}
    if "events" not in body and isinstance(body.get("event"), dict):
        body = dict(body)
        body["events"] = [body["event"]]
    if "events" not in body and (
        body.get("events_path") or body.get("event_path")
    ):
        event_path = Path(
            str(body.get("events_path") or body.get("event_path"))
        )
        if not event_path.is_absolute():
            event_path = ROOT / event_path
        loaded_events = _load_file(event_path)
        if isinstance(loaded_events, dict):
            loaded_events = loaded_events.get("events", loaded_events)
        body = dict(body)
        body["events"] = loaded_events
    with LOCK:
        row = storage.get_project_row(project_id)
        if row is None:
            raise BusinessError(
                make_error(
                    "PROJECT_NOT_FOUND",
                    f"project {project_id} is not loaded",
                    "project_id",
                    details={"project_id": project_id},
                ),
                status_code=404,
            )
        project = load_project(row["project"], provided_project_id=project_id)
        selected, timeline, skipped, remaining_count = _select_events(
            body, project, row
        )
        if row["finalized"] and selected:
            raise BusinessError(
                make_error(
                    "PROJECT_ALREADY_FINALIZED",
                    "project has already been finalized",
                    "project_id",
                    details={"project_id": project_id},
                ),
                status_code=409,
            )
        simulation = _restore_simulation(row)
        steps: list[dict[str, Any]] = []
        for event in selected:
            steps.append(simulation.advance_event(event))

        remaining_after = max(remaining_count, 0)
        explicit_finalize = body.get("finalize")
        if explicit_finalize is None:
            should_finalize = remaining_after == 0
        else:
            should_finalize = bool(explicit_finalize)
        if should_finalize and not simulation.finalized:
            simulation.finalize()

        changed = bool(steps) or simulation.finalized != row["finalized"]
        if changed:
            storage.save_progress(project_id, simulation)
            storage.save_step_snapshots(project_id, steps)
            storage.save_event_steps(project_id, steps)
        ledger = simulation.ledger()
        deferred = ledger["deferred"]
        unreachable = ledger["unreachable"]
        return {
            "ok": True,
            "project_id": project_id,
            "status": "advanced",
            "advanced_event_ids": [event.id for event in selected],
            "advanced_event_count": len(selected),
            "skipped_event_ids": skipped,
            "remaining_event_count": remaining_after,
            "finalized": simulation.finalized,
            "logical_time": simulation.current_time,
            "ledger_digest": ledger_digest(ledger),
            "summary": ledger["summary"],
            "steps": steps,
            "deferred": deferred,
            "unreachable": unreachable,
            "ledger": ledger,
        }


def _all_timeline_applied(project: ProjectSpec, row: dict[str, Any]) -> bool:
    timeline_ids = {event.id for event in project.events}
    applied_ids = {
        _event_identity(event) for event in row["applied_events"]
    }
    return timeline_ids.issubset(applied_ids)


def _do_rebuild_compare(project_id: str) -> dict[str, Any]:
    with LOCK:
        row = storage.get_project_row(project_id)
        if row is None:
            raise BusinessError(
                make_error(
                    "PROJECT_NOT_FOUND",
                    f"project {project_id} is not loaded",
                    "project_id",
                    details={"project_id": project_id},
                ),
                status_code=404,
            )
        project = load_project(row["project"], provided_project_id=project_id)
        incremental = _restore_simulation(row)
        if (
            not incremental.finalized
            and _all_timeline_applied(project, row)
        ):
            incremental.finalize()
            storage.save_progress(project_id, incremental)
            row = storage.get_project_row(project_id)
            if row is None:
                raise BusinessError(
                    make_error(
                        "PROJECT_NOT_FOUND",
                        f"project {project_id} is not loaded",
                        "project_id",
                    ),
                    status_code=404,
                )
        full = replay(
            project,
            row["applied_events"],
            finalize=row["finalized"],
        )
        incremental_ledger = row["ledger"]
        full_ledger = full.ledger()
        report = compare_ledgers(incremental_ledger, full_ledger)
        report["project_id"] = project_id
        report["logical_time"] = incremental_ledger["logical_time"]
        report["applied_event_ids"] = [
            _event_identity(event) for event in row["applied_events"]
        ]
        report_key = hashlib.sha256(
            canonical_json(
                {
                    "incremental": report["incremental_ledger_digest"],
                    "full": report["full_rebuild_ledger_digest"],
                    "events": report["applied_event_ids"],
                    "finalized": row["finalized"],
                }
            ).encode("utf-8")
        ).hexdigest()[:24]
        report["report_key"] = report_key
        storage.save_rebuild_report(project_id, report_key, report)
        return {
            "ok": True,
            "project_id": project_id,
            **report,
            "report": report,
            "incremental_ledger": incremental_ledger,
            "full_rebuild_ledger": full_ledger,
        }


def create_app() -> FastAPI:
    app = FastAPI(
        title="Deep-sea Relay Capacity Ledger",
        version="1.0.0",
        description=(
            "Deterministic, resumable capacity allocation for multi-site relay "
            "chains with interruption and recovery events."
        ),
    )

    @app.exception_handler(BusinessError)
    async def business_error_handler(
        request: Request, exc: BusinessError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.as_payload(),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        location = ".".join(str(item) for item in first.get("loc", []))
        error = BusinessError(
            make_error(
                "REQUEST_VALIDATION_ERROR",
                str(first.get("msg", "request validation failed")),
                location or "request",
            )
        )
        return JSONResponse(status_code=422, content=error.as_payload())

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        error = BusinessError(
            make_error(
                "HTTP_ERROR",
                str(exc.detail),
                "request",
                details={"status_code": exc.status_code},
            ),
            status_code=exc.status_code,
        )
        return JSONResponse(status_code=exc.status_code, content=error.as_payload())

    @app.exception_handler(Exception)
    async def unexpected_error_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        error = BusinessError(
            make_error(
                "INTERNAL_ERROR",
                "internal server error",
                "request",
                details={"type": type(exc).__name__, "message": str(exc)},
            ),
            status_code=500,
        )
        return JSONResponse(status_code=500, content=error.as_payload())

    @app.get("/")
    def root() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "deep-sea-relay-capacity-ledger",
            "version": "1.0.0",
            "docs": "/docs",
            "health": "/health",
            "endpoints": {
                "load": "POST /api/projects/load",
                "advance": "POST /api/projects/{project_id}/advance",
                "ledger": "GET /api/projects/{project_id}/ledger",
                "compare": "POST /api/projects/{project_id}/rebuild/compare",
            },
        }

    @app.get("/health")
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "status": "healthy",
            "database": str(storage.path),
            "projects": len(storage.list_projects()),
        }

    @app.post("/api/projects/load")
    @app.post("/api/projects")
    @app.post("/api/load")
    @app.post("/load")
    def load(
        body: dict[str, Any] | None = Body(default=None)
    ) -> dict[str, Any]:
        return _do_load(body)

    @app.get("/api/projects")
    def list_projects() -> dict[str, Any]:
        return {"ok": True, "projects": storage.list_projects()}

    @app.get("/api/projects/{project_id}")
    def project_info(project_id: str) -> dict[str, Any]:
        row = storage.get_project_row(project_id)
        if row is None:
            raise BusinessError(
                make_error(
                    "PROJECT_NOT_FOUND",
                    f"project {project_id} is not loaded",
                    "project_id",
                ),
                status_code=404,
            )
        return {
            "ok": True,
            "project_id": project_id,
            "checksum": row["checksum"],
            "finalized": row["finalized"],
            "logical_time": row["current_time"],
            "event_count": row["event_count"],
            "ledger_digest": row["ledger_digest"],
            "summary": row["ledger"]["summary"],
        }

    @app.post("/api/projects/{project_id}/advance")
    @app.post("/api/advance")
    @app.post("/advance")
    def advance(
        project_id: str | None = None,
        body: dict[str, Any] | None = Body(default=None),
    ) -> dict[str, Any]:
        if project_id is None:
            project_id = str((body or {}).get("project_id") or "")
        if not project_id:
            raise BusinessError(
                make_error(
                    "PROJECT_ID_REQUIRED",
                    "project_id is required",
                    "project_id",
                )
            )
        return _do_advance(project_id, body)

    @app.get("/api/projects/{project_id}/ledger")
    @app.get("/api/ledger/{project_id}")
    @app.get("/ledger/{project_id}")
    def ledger(
        project_id: str,
        step: int | None = Query(default=None),
    ) -> dict[str, Any]:
        with LOCK:
            row = storage.get_project_row(project_id)
            if row is None:
                raise BusinessError(
                    make_error(
                        "PROJECT_NOT_FOUND",
                        f"project {project_id} is not loaded",
                        "project_id",
                    ),
                    status_code=404,
                )
            if step is None:
                return _ledger_response(
                    project_id,
                    row["ledger"],
                    finalized=row["finalized"],
                )
            snapshot = storage.get_snapshot(project_id, event_count=step)
            if snapshot is None:
                raise BusinessError(
                    make_error(
                        "LEDGER_STEP_NOT_FOUND",
                        f"no ledger snapshot at event step {step}",
                        "step",
                        details={"step": step},
                    ),
                    status_code=404,
                )
            return _ledger_response(
                project_id,
                snapshot["ledger"],
                step=snapshot["event_count"],
                finalized=snapshot["finalized"],
            )

    @app.get("/api/projects/{project_id}/events")
    @app.get("/api/projects/{project_id}/history")
    def event_history(project_id: str) -> dict[str, Any]:
        row = storage.get_project_row(project_id)
        if row is None:
            raise BusinessError(
                make_error(
                    "PROJECT_NOT_FOUND",
                    f"project {project_id} is not loaded",
                    "project_id",
                ),
                status_code=404,
            )
        return {
            "ok": True,
            "project_id": project_id,
            "timeline": row["timeline"],
            "applied_event_ids": [
                _event_identity(event) for event in row["applied_events"]
            ],
            "finalized": row["finalized"],
            "events": storage.get_event_results(project_id),
        }

    @app.get("/api/projects/{project_id}/deferred")
    def deferred_groups(project_id: str) -> dict[str, Any]:
        row = storage.get_project_row(project_id)
        if row is None:
            raise BusinessError(
                make_error(
                    "PROJECT_NOT_FOUND",
                    f"project {project_id} is not loaded",
                    "project_id",
                ),
                status_code=404,
            )
        return {
            "ok": True,
            "project_id": project_id,
            "deferred": row["ledger"]["deferred"],
        }

    @app.get("/api/projects/{project_id}/unreachable")
    def unreachable_groups(project_id: str) -> dict[str, Any]:
        row = storage.get_project_row(project_id)
        if row is None:
            raise BusinessError(
                make_error(
                    "PROJECT_NOT_FOUND",
                    f"project {project_id} is not loaded",
                    "project_id",
                ),
                status_code=404,
            )
        return {
            "ok": True,
            "project_id": project_id,
            "unreachable": row["ledger"]["unreachable"],
        }

    @app.post("/api/projects/{project_id}/rebuild/compare")
    @app.post("/api/projects/{project_id}/compare")
    @app.post("/api/projects/{project_id}/rebuild")
    @app.post("/api/rebuild")
    @app.get("/api/rebuild")
    @app.post("/rebuild/{project_id}")
    @app.post("/rebuild")
    @app.get("/rebuild/{project_id}")
    @app.get("/rebuild")
    @app.get("/api/projects/{project_id}/rebuild/compare")
    @app.get("/api/projects/{project_id}/compare")
    @app.get("/api/projects/{project_id}/rebuild")
    def rebuild_compare(project_id: str | None = None, body: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
        if project_id is None:
            project_id = str((body or {}).get("project_id") or "")
        if not project_id:
            raise BusinessError(
                make_error(
                    "PROJECT_ID_REQUIRED",
                    "project_id is required",
                    "project_id",
                )
            )
        return _do_rebuild_compare(project_id)

    @app.get("/api/projects/{project_id}/rebuild/reports")
    def rebuild_reports(project_id: str) -> dict[str, Any]:
        if not storage.project_exists(project_id):
            raise BusinessError(
                make_error(
                    "PROJECT_NOT_FOUND",
                    f"project {project_id} is not loaded",
                    "project_id",
                ),
                status_code=404,
            )
        return {
            "ok": True,
            "project_id": project_id,
            "reports": storage.get_rebuild_reports(project_id),
        }

    return app


app = create_app()
