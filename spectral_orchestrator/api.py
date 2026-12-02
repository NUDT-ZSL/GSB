from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict

from .engine import OrchestratorEngine
from .errors import BusinessError


class AdvanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str | None = None
    expected_sequence: int | None = None


def _engine_from_request(request: Request) -> OrchestratorEngine:
    return request.app.state.engine


def create_app(
    data_dir: str | Path | None = None,
    db_path: str | Path | None = None,
) -> FastAPI:
    resolved_data_dir = Path(
        data_dir
        or os.environ.get("GSB_DATA_DIR")
        or Path.cwd() / "data"
    )
    resolved_db_path = Path(
        db_path
        or os.environ.get("GSB_DB_PATH")
        or resolved_data_dir / "orchestrator.db"
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = OrchestratorEngine(resolved_data_dir, resolved_db_path)
        app.state.engine = engine
        try:
            yield
        finally:
            engine.close()

    app = FastAPI(
        title="GSB Spectral Training Orchestrator",
        version="1.0.0",
        lifespan=lifespan,
    )

    @app.exception_handler(BusinessError)
    async def business_error_handler(
        _request: Request,
        exc: BusinessError,
    ) -> JSONResponse:
        return JSONResponse(status_code=200, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=200,
            content={
                "ok": False,
                "error_code": 6001,
                "error_name": "REQUEST_INVALID",
                "message": "request body or parameters are invalid",
                "details": {"errors": exc.errors()},
            },
        )

    @app.exception_handler(Exception)
    async def internal_error_handler(
        _request: Request,
        exc: Exception,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error_code": 9000,
                "error_name": "INTERNAL_ERROR",
                "message": str(exc),
                "details": {"exception_type": type(exc).__name__},
            },
        )

    @app.get("/")
    def root() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "GSB Spectral Training Orchestrator",
            "data_dir": str(resolved_data_dir),
            "db_path": str(resolved_db_path),
            "endpoints": {
                "advance": "POST /api/v1/advance",
                "assignments": "GET /api/v1/assignments",
                "report": "GET /api/v1/report",
                "events": "GET /api/v1/events",
                "checkpoints": "GET /api/v1/checkpoints",
            },
        }

    @app.get("/health")
    def health(request: Request) -> dict[str, Any]:
        engine = _engine_from_request(request)
        return {
            "ok": True,
            "sequence": engine.state["advance_sequence"],
            "checkpoint_version": engine.state["checkpoint_version"],
            "restore_fallback_used": engine.restore_result.fallback_used,
        }

    @app.post("/api/v1/advance")
    @app.post("/api/advance")
    @app.post("/advance")
    def advance(
        request: Request,
        payload: AdvanceRequest | None = Body(default=None),
    ) -> dict[str, Any]:
        payload = payload or AdvanceRequest()
        engine = _engine_from_request(request)
        return engine.advance(
            event_id=payload.event_id,
            expected_sequence=payload.expected_sequence,
        )

    @app.get("/api/v1/assignments")
    @app.get("/api/assignments")
    @app.get("/assignments")
    def assignments(request: Request) -> dict[str, Any]:
        return _engine_from_request(request).assignments_view()

    @app.get("/api/v1/validation")
    def validation(request: Request) -> dict[str, Any]:
        view = _engine_from_request(request).assignments_view()
        return {
            "ok": True,
            "sequence": view["sequence"],
            "validation_summary": view["validation_summary"],
            "rejections": view["rejections"],
            "accepted_members": [
                member
                for member in view["members"]
                if member["status"] in {"assigned", "waiting", "failed"}
            ],
        }

    @app.get("/api/v1/report")
    @app.get("/api/report")
    @app.get("/report")
    def report(request: Request) -> dict[str, Any]:
        return _engine_from_request(request).report()

    @app.get("/api/v1/report/export")
    def report_export(request: Request) -> Response:
        payload = _engine_from_request(request).report()
        content = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
        return Response(
            content=content,
            media_type="application/json",
            headers={
                "Content-Disposition": (
                    'attachment; filename="continuation-validity-report.json"'
                )
            },
        )

    @app.get("/api/v1/events")
    @app.get("/api/events")
    def events(request: Request) -> dict[str, Any]:
        return _engine_from_request(request).events_view()

    @app.get("/api/v1/checkpoints")
    def checkpoints(request: Request) -> dict[str, Any]:
        return _engine_from_request(request).checkpoints_view()

    @app.get("/api/v1/state")
    def state(request: Request) -> dict[str, Any]:
        return _engine_from_request(request).assignments_view()

    return app


app = create_app()

