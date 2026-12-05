"""Deterministic adjudication errors."""

from __future__ import annotations

from typing import Any


class AdjudicationError(Exception):
    code = "E_ADJUDICATION"

    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.details}


class ColumnUndefinedError(AdjudicationError):
    code = "E_COL_UNDEFINED"

    def __init__(self, column: str, version: int, version_code: str,
                 undefined_columns: list[str] | None = None):
        details = {
            "column": column,
            "undefined_columns": undefined_columns or [column],
            "version": version,
            "version_code": version_code,
        }
        message = (
            f"列 {column} 在字典版本 v{version}（{version_code}）中尚未定义；"
            "会话必须绑定起始字典版本，不能按最新字典解析。"
        )
        super().__init__(message, details)


class ParamNormalizeError(AdjudicationError):
    code = "E_PARAM_NORMALIZE"

    def __init__(self, field: str, raw: Any, version: int, version_code: str,
                 domain: str | None = None, reason: str = "编码域中无匹配写法"):
        details = {
            "field": field,
            "raw": raw,
            "version": version,
            "version_code": version_code,
            "domain": domain,
            "reason": reason,
        }
        message = (
            f"参数归一化失败：字段 {field} 的取值 {raw!r} 不符合字典版本 "
            f"v{version}（{version_code}）编码域{(' ' + domain) if domain else ''}；{reason}。"
        )
        super().__init__(message, details)


class ReplayMismatchError(AdjudicationError):
    code = "E_REPLAY_MISMATCH"
