"""Business error codes for craft-candidate adjudication.

Every error code carries the ``E_`` prefix required by the task and a fixed
integer HTTP status code so the FastAPI layer never leaks an exception stack.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ErrorCode:
    code: str
    http_status: int
    message: str


E_UNKNOWN_PROCESS = ErrorCode(
    "E_UNKNOWN_PROCESS", 404, "工序编号在已装载样本包中不存在"
)
E_BLANK_CANDIDATE = ErrorCode(
    "E_BLANK_CANDIDATE", 422, "候选说明文本为空白，无法进入判定"
)
E_INVALID_THRESHOLD = ErrorCode(
    "E_INVALID_THRESHOLD", 422, "术语误用阈值必须为非负整数"
)
E_NO_PACKAGE = ErrorCode(
    "E_NO_PACKAGE", 409, "尚未装载工序样本包与候选响应包"
)
E_LOAD_FAILED = ErrorCode(
    "E_LOAD_FAILED", 400, "样本包/候选响应包结构校验失败"
)
E_DUPLICATE_CANDIDATE = ErrorCode(
    "E_DUPLICATE_CANDIDATE", 409, "同一适配器与工序下的候选标识重复"
)


class AdjudicationError(Exception):
    """Raised for expected business failures; never returned as a stack."""

    def __init__(self, error: ErrorCode, detail: str | None = None) -> None:
        super().__init__(detail or error.message)
        self.error = error
        self.detail = detail or error.message

    def to_body(self) -> dict:
        return {
            "error": self.error.code,
            "status": self.error.http_status,
            "message": self.error.message,
            "detail": self.detail,
        }
