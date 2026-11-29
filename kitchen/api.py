from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, Query
from fastapi.responses import JSONResponse

from .engine import EngineConflictError, EngineRequestError, KitchenEngine
from .scheduler import SchedulingError
from .storage import Storage
from .validation import ValidationFailure, infer_dishes_payload


def create_app(
    *,
    db_path: str | Path | None = None,
    sample_dir: str | Path | None = None,
) -> FastAPI:
    resolved_db = Path(db_path or os.getenv("KITCHEN_DB", "data/kitchen.db"))
    resolved_samples = Path(sample_dir or os.getenv("KITCHEN_SAMPLE_DIR", "samples"))
    engine = KitchenEngine(Storage(resolved_db), sample_dir=resolved_samples)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        engine.storage.close()

    app = FastAPI(
        title="Central Kitchen Scheduling Kernel",
        description=(
            "Deterministic local scheduling, rollback compensation, local replay and "
            "local-vs-full reconciliation for central-kitchen order streams."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.engine = engine
    app.state.db_path = str(resolved_db)
    app.state.sample_dir = str(resolved_samples)

    @app.exception_handler(ValidationFailure)
    async def validation_failure_handler(_, exc: ValidationFailure):
        return JSONResponse(
            status_code=422,
            content={"message": "input validation failed", **exc.summary},
        )

    @app.exception_handler(EngineConflictError)
    async def conflict_handler(_, exc: EngineConflictError):
        return JSONResponse(status_code=409, content={"message": str(exc)})

    @app.exception_handler(EngineRequestError)
    async def request_error_handler(_, exc: EngineRequestError):
        content: dict[str, Any] = {"message": str(exc)}
        if isinstance(exc.details, dict):
            content.update(exc.details)
        elif exc.details is not None:
            content["details"] = exc.details
        return JSONResponse(status_code=exc.status_code, content=content)

    @app.exception_handler(SchedulingError)
    async def scheduling_error_handler(_, exc: SchedulingError):
        return JSONResponse(
            status_code=409,
            content={"message": str(exc), "details": exc.details},
        )

    @app.get("/")
    def root():
        return {
            "service": "central-kitchen-scheduling-kernel",
            "version": "1.0.0",
            "docs": "/docs",
            "endpoints": {
                "health": "/health",
                "load_sample": "POST /api/sample/load",
                "generate_sample": "POST /api/sample/generate",
                "submit_event": "POST /api/events",
                "plan": "GET /api/plan",
                "compensations": "GET /api/compensations",
                "reconciliation": "GET /api/reconciliation",
                "plan_versions": "GET /api/plan/versions",
                "events": "GET /api/events",
            },
        }

    @app.get("/health")
    def health():
        summary = engine.get_summary()
        return {
            "status": "ok",
            "loaded": summary["loaded"],
            "version": summary["version"],
            "event_seq": summary["event_seq"],
            "db_path": str(resolved_db),
            "sample_dir": str(resolved_samples),
        }

    @app.get("/api/summary")
    def summary():
        return engine.get_summary()

    @app.get("/api/validation")
    def validation_summary():
        return engine.get_validation_summary()

    @app.post("/api/sample/load")
    @app.post("/api/samples/load", include_in_schema=False)
    @app.post("/load-sample", include_in_schema=False)
    def load_sample(payload: dict[str, Any] | None = Body(default=None)):
        body = payload or {}
        force = bool(body.get("force", False))
        if any(key in body for key in ("dishes", "stations", "orders")):
            stations_payload = body.get("stations")
            orders_payload = body.get("orders")
            dishes_payload = body.get("dishes")
            if stations_payload is None or orders_payload is None:
                raise EngineRequestError(
                    "inline loading requires both 'stations' and 'orders'",
                    status_code=422,
                    details={"valid": False},
                )
            if dishes_payload is None:
                dishes_payload = infer_dishes_payload(stations_payload, orders_payload)
            return engine.load_dataset(
                dishes_payload=dishes_payload,
                stations_payload=stations_payload,
                orders_payload=orders_payload,
                force=force,
                source="inline",
            )
        return engine.load_sample_files(
            force=force,
            replay_events=bool(body.get("replay_events", False)),
        )

    @app.post("/api/sample/generate")
    @app.post("/sample/generate", include_in_schema=False)
    def generate_sample(payload: dict[str, Any] | None = Body(default=None)):
        body = payload or {}
        try:
            seed = int(body.get("seed", 20260501))
        except (TypeError, ValueError) as exc:
            raise EngineRequestError(
                "seed must be an integer",
                status_code=422,
                details={"valid": False},
            ) from exc
        force = bool(body.get("force", True))
        return engine.generate_and_load_sample(
            seed=seed,
            force=force,
            replay_events=bool(body.get("replay_events", False)),
        )

    @app.get("/api/sample/events")
    @app.get("/sample/events", include_in_schema=False)
    def sample_events():
        return {"events": engine.get_sample_events()}

    @app.post("/api/load")
    @app.post("/load", include_in_schema=False)
    def load_alias(payload: dict[str, Any] | None = Body(default=None)):
        body = payload or {}
        if "seed" in body and not any(key in body for key in ("dishes", "stations", "orders")):
            try:
                seed = int(body["seed"])
            except (TypeError, ValueError) as exc:
                raise EngineRequestError(
                    "seed must be an integer",
                    status_code=422,
                    details={"valid": False},
                ) from exc
            return engine.generate_and_load_sample(
                seed=seed,
                force=bool(body.get("force", True)),
                replay_events=bool(body.get("replay_events", False)),
            )
        return load_sample(body)

    @app.post("/api/events")
    @app.post("/events", include_in_schema=False)
    @app.post("/api/submit_event", include_in_schema=False)
    @app.post("/submit_event", include_in_schema=False)
    def submit_event(payload: Any = Body(...)):
        return engine.submit_event(payload)

    @app.post("/api/events/batch")
    @app.post("/events/batch", include_in_schema=False)
    def submit_events_batch(payload: dict[str, Any] = Body(...)):
        events = payload.get("events")
        if not isinstance(events, list):
            raise EngineRequestError(
                "body must contain an 'events' list",
                status_code=422,
                details={"valid": False},
            )
        results = []
        for event in events:
            results.append(engine.submit_event(event))
        return {"count": len(results), "results": results}

    @app.get("/api/events")
    @app.get("/events", include_in_schema=False)
    def list_events(limit: int = Query(default=100, ge=1, le=1000)):
        return {"events": engine.list_events(limit=limit)}

    @app.get("/api/events/{event_id}")
    def get_event(event_id: str):
        return engine.get_event(event_id)

    @app.get("/api/plan")
    @app.get("/plan", include_in_schema=False)
    @app.get("/api/current_plan", include_in_schema=False)
    @app.get("/current_plan", include_in_schema=False)
    def get_plan():
        return engine.get_plan()

    @app.get("/api/plan/full")
    @app.get("/plan/full", include_in_schema=False)
    def get_full_plan():
        return engine.get_full_plan()

    @app.get("/api/plan/versions")
    @app.get("/plan/versions", include_in_schema=False)
    def list_plan_versions():
        return {"versions": engine.list_plan_versions()}

    @app.get("/api/plan/versions/{version}")
    def get_plan_version(version: int):
        return engine.get_plan_version(version)

    @app.get("/api/compensations")
    @app.get("/compensations", include_in_schema=False)
    @app.get("/api/compensation_records", include_in_schema=False)
    @app.get("/compensation_records", include_in_schema=False)
    def list_compensations(
        event_id: str | None = Query(default=None),
        event: str | None = Query(default=None, include_in_schema=False),
    ):
        selected_event = event_id or event
        rows = engine.list_compensations(event_id=selected_event)
        return {
            "count": len(rows),
            "event_id": selected_event,
            "compensations": rows,
        }

    @app.get("/api/reconciliation")
    @app.get("/reconciliation", include_in_schema=False)
    @app.get("/api/consistency_report", include_in_schema=False)
    @app.get("/consistency_report", include_in_schema=False)
    def latest_reconciliation():
        return engine.latest_reconciliation()

    @app.post("/api/reconciliation/recompute")
    def recompute_reconciliation():
        return engine.recompute_reconciliation()

    @app.get("/api/reconciliations")
    def list_reconciliations(limit: int = Query(default=100, ge=1, le=1000)):
        return {"reconciliations": engine.list_reconciliations(limit=limit)}

    @app.post("/api/reset")
    @app.post("/reset", include_in_schema=False)
    def reset():
        return engine.reset()

    return app


app = create_app()
