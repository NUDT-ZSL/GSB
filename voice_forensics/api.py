from __future__ import annotations

from pathlib import Path
import traceback
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import FeatureConfig, VerificationConfig
from .db import Database
from .errors import AppError
from .schemas import (
    ErrorResponse,
    RegistrationRequest,
    VerificationRequest,
)
from .service import VerificationService


def create_app(
    *,
    db_path: str | Path | None = None,
    feature_config: FeatureConfig | None = None,
    verification_config: VerificationConfig | None = None,
) -> FastAPI:
    features = feature_config or FeatureConfig()
    verification = verification_config or VerificationConfig()
    if db_path is not None:
        verification = VerificationConfig(
            default_target_far=verification.default_target_far,
            score_std_floor=verification.score_std_floor,
            default_score_scale=verification.default_score_scale,
            single_registration_threshold=verification.single_registration_threshold,
            db_path=Path(db_path),
            max_evidence_items=verification.max_evidence_items,
        )
    database = Database(verification.db_path)
    service = VerificationService(database, features, verification)

    app = FastAPI(
        title="司法取证声纹验证服务",
        version="1.0.0",
        description=(
            "离线信道归一、说话人嵌入、目标 FAR 校准、多片段时长加权裁决"
            "与可追溯取证报告服务。"
        ),
    )
    app.state.service = service
    app.state.feature_config = features
    app.state.verification_config = verification

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        return _error_response(
            exc.code,
            exc.message,
            exc.status_code,
            exc.details,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        try:
            raw_errors = exc.errors(include_url=False, include_context=False)
        except TypeError:
            raw_errors = exc.errors()
        errors = [
            {
                "type": str(error.get("type", "validation_error")),
                "loc": list(error.get("loc", ())),
                "msg": str(error.get("msg", "invalid value")),
            }
            for error in raw_errors
        ]
        code = _validation_error_code(errors)
        return _error_response(
            code,
            _validation_error_message(code),
            422,
            {"validation_errors": errors},
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code = "TASK_NOT_FOUND" if exc.status_code == 404 else "INVALID_REQUEST"
        return _error_response(code, str(exc.detail), exc.status_code)

    @app.exception_handler(Exception)
    async def unexpected_error_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        traceback.print_exc()
        return _error_response(
            "STORAGE_ERROR",
            "服务处理请求时发生内部错误",
            500,
            {"type": type(exc).__name__},
        )

    @app.get("/", tags=["system"])
    def root() -> dict[str, Any]:
        return {
            "service": "voice-forensics",
            "version": "1.0.0",
            "api_base": "/api/v1",
            "feature_version": features.feature_version,
            "embedding_dim": features.embedding_dim,
            "endpoints": {
                "register": "POST /api/v1/registrations",
                "verify": "POST /api/v1/verifications",
                "report": "GET /api/v1/tasks/{task_id}/report",
                "history": "GET /api/v1/tasks/{task_id}/history",
                "version": "GET /api/v1/tasks/{task_id}/versions/{version}",
            },
        }

    @app.get("/api/v1/health", tags=["system"])
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "database": str(verification.db_path),
            "feature_version": features.feature_version,
        }

    @app.post(
        "/api/v1/registrations",
        tags=["registration"],
        responses={422: {"model": ErrorResponse}},
    )
    def submit_registration(request: RegistrationRequest) -> dict[str, Any]:
        return service.register(request)

    @app.post(
        "/api/v1/verifications",
        tags=["verification"],
        responses={422: {"model": ErrorResponse}},
    )
    def submit_verification(request: VerificationRequest) -> dict[str, Any]:
        response, _ = service.verify(request)
        return response

    @app.get(
        "/api/v1/tasks/{task_id}/report",
        tags=["report"],
        responses={404: {"model": ErrorResponse}},
    )
    def get_report(task_id: str) -> dict[str, Any]:
        return service.get_report(task_id)

    @app.get(
        "/api/v1/tasks/{task_id}/history",
        tags=["report"],
        responses={404: {"model": ErrorResponse}},
    )
    def get_history(task_id: str) -> dict[str, Any]:
        service.get_report(task_id)
        return {
            "task_id": task_id,
            "versions": database.list_decision_summaries(task_id),
        }

    @app.get(
        "/api/v1/tasks/{task_id}/versions/{version}",
        tags=["report"],
        responses={404: {"model": ErrorResponse}},
    )
    def get_version(task_id: str, version: int) -> dict[str, Any]:
        return service.get_version(task_id, version)

    # Short aliases keep local integrations simple while the versioned routes
    # remain the documented contract.
    app.add_api_route(
        "/registrations",
        submit_registration,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        "/verifications",
        submit_verification,
        methods=["POST"],
        include_in_schema=False,
    )
    app.add_api_route(
        "/tasks/{task_id}/report",
        get_report,
        methods=["GET"],
        include_in_schema=False,
    )
    app.add_api_route(
        "/api/v1/tasks/{task_id}",
        get_report,
        methods=["GET"],
        include_in_schema=False,
    )
    app.add_api_route(
        "/api/v1/comparisons/{task_id}/report",
        get_report,
        methods=["GET"],
        include_in_schema=False,
    )
    return app


app = create_app()


def _error_response(
    code: str,
    message: str,
    status_code: int,
    details: Any | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details,
            }
        },
    )


def _validation_error_code(errors: list[dict[str, Any]]) -> str:
    fields = " ".join(str(error.get("loc", ())) for error in errors)
    if "target_far" in fields:
        return "INVALID_TARGET_FAR"
    if any(
        name in fields
        for name in (
            "calibration",
            "calibration_scores",
            "impostor_scores",
            "non_target_scores",
            "negative_scores",
            "target_scores",
        )
    ):
        return "INVALID_CALIBRATION"
    if any(name in fields for name in ("channel", "channels", "sample_rate")):
        return "MISSING_CHANNEL_METADATA"
    return "INVALID_REQUEST"


def _validation_error_message(code: str) -> str:
    return {
        "INVALID_TARGET_FAR": "target_far 必须是 (0, 1) 之间的有限数值",
        "INVALID_CALIBRATION": "校准配置无效",
        "MISSING_CHANNEL_METADATA": "片段信道元数据缺失或格式无效",
        "INVALID_REQUEST": "请求体格式无效",
    }[code]
