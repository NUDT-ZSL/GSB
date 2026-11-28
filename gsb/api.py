from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from . import __version__
from .generator import DEFAULT_SEED, generate_project
from .reporting import build_report
from .service import NetworkService


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PROJECT_DIR = Path(
    os.environ.get("GSB_PROJECT_DIR", BASE_DIR / "data" / "network_project")
)
DEFAULT_DB_PATH = Path(
    os.environ.get("GSB_DB_PATH", BASE_DIR / "data" / "gsb.sqlite3")
)


class MeasurementIn(BaseModel):
    message_id: str
    terminal_id: str
    access_point_id: str
    t1_terminal_tx_us: int
    t2_platform_rx_us: int
    t3_platform_tx_us: int
    t4_terminal_rx_us: int


class MeasurementBatchIn(BaseModel):
    measurements: list[MeasurementIn] = Field(default_factory=list)
    process: bool = False


class EventIn(BaseModel):
    event_id: str | None = None
    event_type: str = "handover"
    terminal_id: str
    time_us: int
    from_access_point_id: str
    to_access_point_id: str
    affected_link_ids: list[str] | None = None
    reason: str = ""


def ensure_project(project_dir: str | Path, seed: int = DEFAULT_SEED) -> Path:
    root = Path(project_dir)
    if not (root / "manifest.json").exists():
        generate_project(root, seed=seed, force=True)
    return root


def create_app(
    project_dir: str | Path | None = None,
    db_path: str | Path | None = None,
) -> FastAPI:
    project_root = ensure_project(project_dir or DEFAULT_PROJECT_DIR)
    database = Path(db_path or DEFAULT_DB_PATH)
    service = NetworkService(project_root, database)

    @asynccontextmanager
    async def lifespan(_application: FastAPI):
        yield
        service.close()

    application = FastAPI(
        title="机场地面保障网络时钟与链路估计服务",
        version=__version__,
        description=(
            "本地航班地面保障协同网络的双向测量解析、时钟偏差/单向时延递推估计、"
            "异常剔除、链路归因、SQLite 续算和增量事件重算服务。"
        ),
        lifespan=lifespan,
    )
    application.state.service = service

    @application.get("/", response_class=HTMLResponse)
    def dashboard() -> str:
        return (Path(__file__).parent / "static" / "index.html").read_text(
            encoding="utf-8"
        )

    @application.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @application.get("/api/status")
    def status() -> dict[str, Any]:
        return service.status()

    @application.get("/api/terminals")
    def terminals() -> dict[str, Any]:
        return {
            "count": len(service.storage.get_terminals()),
            "terminals": service.storage.get_terminals(),
        }

    @application.get("/api/links")
    def links() -> dict[str, Any]:
        return {
            "count": len(service.storage.get_links()),
            "links": service.storage.get_links(),
        }

    @application.get("/api/events")
    def events(terminal_id: str | None = None) -> dict[str, Any]:
        values = service.storage.get_events(terminal_id)
        return {
            "count": len(values),
            "events": [
                {
                    "event_id": item.event_id,
                    "event_type": item.event_type,
                    "terminal_id": item.terminal_id,
                    "time_us": item.time_us,
                    "from_access_point_id": item.from_access_point_id,
                    "to_access_point_id": item.to_access_point_id,
                    "affected_link_ids": list(item.affected_link_ids),
                    "reason": item.reason,
                    "source": item.source,
                }
                for item in values
            ],
        }

    @application.get("/api/terminals/{terminal_id}/bias")
    def terminal_bias(
        terminal_id: str,
        start_us: int | None = None,
        end_us: int | None = None,
        include_rejected: bool = False,
    ) -> dict[str, Any]:
        if terminal_id not in service.storage.get_terminal_ids():
            raise HTTPException(status_code=404, detail="terminal not found")
        return service.bias_series(
            terminal_id,
            start_us=start_us,
            end_us=end_us,
            include_rejected=include_rejected,
        )

    @application.get("/api/terminals/{terminal_id}/replay")
    def terminal_replay(
        terminal_id: str,
        start_us: int | None = None,
        end_us: int | None = None,
        include_truth: bool = False,
    ) -> dict[str, Any]:
        if terminal_id not in service.storage.get_terminal_ids():
            raise HTTPException(status_code=404, detail="terminal not found")
        return service.replay(
            terminal_id,
            start_us=start_us,
            end_us=end_us,
            include_truth=include_truth,
        )

    @application.get("/api/terminals/{terminal_id}/segments")
    def terminal_segments(terminal_id: str) -> dict[str, Any]:
        if terminal_id not in service.storage.get_terminal_ids():
            raise HTTPException(status_code=404, detail="terminal not found")
        return service.segments(terminal_id)

    @application.get("/api/terminals/{terminal_id}/checkpoint")
    def terminal_checkpoint(terminal_id: str) -> dict[str, Any]:
        if terminal_id not in service.storage.get_terminal_ids():
            raise HTTPException(status_code=404, detail="terminal not found")
        return service.checkpoint(terminal_id)

    @application.get("/api/links/{link_id}/anomalies")
    def link_anomalies(
        link_id: str,
        start_us: int | None = None,
        end_us: int | None = None,
    ) -> dict[str, Any]:
        known_links = {item["link_id"] for item in service.storage.get_links()}
        if link_id not in known_links:
            raise HTTPException(status_code=404, detail="link not found")
        values = service.storage.get_anomalies(
            link_id=link_id,
            start_us=start_us,
            end_us=end_us,
        )
        return {
            "link_id": link_id,
            "count": len(values),
            "anomalies": values,
        }

    @application.get("/api/anomalies")
    def anomalies(
        link_id: str | None = None,
        start_us: int | None = None,
        end_us: int | None = None,
    ) -> dict[str, Any]:
        values = service.storage.get_anomalies(
            link_id=link_id,
            start_us=start_us,
            end_us=end_us,
        )
        return {"count": len(values), "anomalies": values}

    @application.get("/api/structural-errors")
    def structural_errors() -> dict[str, Any]:
        values = service.storage.get_structural_errors()
        return {"count": len(values), "errors": values}

    @application.post("/api/events")
    def submit_event(payload: EventIn) -> dict[str, Any]:
        try:
            return service.add_event(
                event_type=payload.event_type,
                terminal_id=payload.terminal_id,
                time_us=payload.time_us,
                from_access_point_id=payload.from_access_point_id,
                to_access_point_id=payload.to_access_point_id,
                affected_link_ids=payload.affected_link_ids,
                reason=payload.reason,
                event_id=payload.event_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post("/api/measurements")
    def submit_measurements(payload: MeasurementBatchIn) -> dict[str, Any]:
        return service.ingest_measurements(
            [item.model_dump() for item in payload.measurements],
            process=payload.process,
        )

    @application.post("/api/resume")
    def resume() -> dict[str, Any]:
        return service.resume()

    @application.get("/api/report")
    def report() -> dict[str, Any]:
        return build_report(service)

    @application.get("/api/batches")
    def batches(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
        values = service.storage.get_batches(limit)
        return {"count": len(values), "batches": values}

    return application


app = create_app()
