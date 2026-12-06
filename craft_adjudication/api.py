"""FastAPI application exposing load/judge/pair/report endpoints on loopback."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .errors import AdjudicationError
from .generator import DEFAULT_SEED
from .pipeline import Pipeline


class LoadRequest(BaseModel):
    seed: int = Field(default=DEFAULT_SEED, ge=0)


class InlineJudgeRequest(BaseModel):
    process_id: str
    adapter_id: str
    text: str
    misuse_threshold: int = Field(default=0)


class JudgeAllRequest(BaseModel):
    misuse_threshold: int = Field(default=0)


def create_app(base_dir: Path | None = None) -> FastAPI:
    app = FastAPI(
        title="工艺候选偏好裁决服务",
        version="1.0.0",
        docs_url="/docs",
    )
    base = Path(base_dir) if base_dir else Path(__file__).resolve().parent
    pipeline = Pipeline(base)

    @app.exception_handler(AdjudicationError)
    async def handle_business_error(
        request: Request, exc: AdjudicationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.error.http_status,
            content=exc.to_body(),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        missing_text = any(
            item.get("type") == "missing" and item.get("loc", [""])[-1] == "text"
            for item in exc.errors()
        )
        invalid_field = exc.errors()[0].get("loc", [""])[-1] if exc.errors() else ""
        if missing_text or invalid_field == "text":
            code = "E_BLANK_CANDIDATE"
            message = "候选说明文本为空白，无法进入判定"
        elif invalid_field == "misuse_threshold":
            code = "E_INVALID_THRESHOLD"
            message = "术语误用阈值必须为非负整数"
        elif invalid_field == "process_id":
            code = "E_UNKNOWN_PROCESS"
            message = "工序编号字段非法"
        else:
            code = "E_INVALID_REQUEST"
            message = "请求体字段校验失败"
        return JSONResponse(
            status_code=422,
            content={
                "error": code,
                "status": 422,
                "message": message,
                "detail": exc.errors(),
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected(
        request: Request, exc: Exception
    ) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={
                "error": "E_INTERNAL",
                "status": 500,
                "message": "服务内部错误，请查看服务日志",
                "detail": type(exc).__name__,
            },
        )

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "loaded": pipeline.package is not None}

    @app.post("/api/load")
    async def load(request: LoadRequest) -> dict:
        return pipeline.load(request.seed)

    @app.post("/api/judge")
    async def judge(request: InlineJudgeRequest) -> dict:
        return pipeline.judge_inline(
            process_id=request.process_id,
            adapter_id=request.adapter_id,
            text=request.text,
            misuse_threshold=request.misuse_threshold,
        )

    @app.post("/api/judge-all")
    async def judge_all(request: JudgeAllRequest) -> dict:
        judgments = pipeline.adjudicate_all(request.misuse_threshold)
        return {
            "total": len(judgments),
            "judgments": judgments,
        }

    @app.post("/api/pair")
    async def pair() -> dict:
        groups = pipeline.pair()
        return {
            "total": len(groups),
            "groups": groups,
        }

    @app.post("/api/report")
    async def report() -> dict:
        return pipeline.build_verdict_report()

    @app.post("/api/run-all")
    async def run_all(request: LoadRequest) -> dict:
        return pipeline.run_all(request.seed)

    return app


app = create_app()
