from __future__ import annotations

from typing import Any


class AnalysisError(Exception):
    code = "E_ANALYSIS"
    exit_code = 1

    def __init__(
        self,
        message: str,
        *,
        expression_id: str | None = None,
        node_id: int | None = None,
        position: int | None = None,
        span: tuple[int, int] | list[int] | None = None,
        batch_id: str | None = None,
        plan_kind: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.expression_id = expression_id
        self.node_id = node_id
        self.position = position
        self.span = list(span) if span is not None else None
        self.batch_id = batch_id
        self.plan_kind = plan_kind
        self.extra = extra or {}

    def as_dict(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.expression_id is not None:
            error["expression_id"] = self.expression_id
        if self.node_id is not None:
            error["node_id"] = self.node_id
        if self.position is not None:
            error["position"] = self.position
        if self.span is not None:
            error["span"] = self.span
        if self.batch_id is not None:
            error["batch_id"] = self.batch_id
        if self.plan_kind is not None:
            error["plan_kind"] = self.plan_kind
        error.update(self.extra)
        return error

    def to_payload(self) -> dict[str, Any]:
        return {"ok": False, "error": self.as_dict()}


class ExprError(AnalysisError):
    code = "E_EXPR"
    exit_code = 2


class FoldError(AnalysisError):
    code = "E_FOLD"
    exit_code = 3


class RuntimeEvalError(AnalysisError):
    code = "E_RUNTIME"
    exit_code = 4


class QueryError(AnalysisError):
    code = "E_QUERY"
    exit_code = 5


class DataError(AnalysisError):
    code = "E_DATA"
    exit_code = 6
