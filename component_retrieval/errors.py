"""Business error types shared by ingestion, search and evaluation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


ERROR_CATALOG: dict[str, dict[str, Any]] = {
    "E_EMPTY_QUERY": {
        "message": "查询文本与截图均为空",
        "http_like_status": 400,
    },
    "E_QUERY_INVALID": {
        "message": "查询记录结构不合法",
        "http_like_status": 400,
    },
    "E_SCREENSHOT_NOT_FOUND": {
        "message": "截图文件不存在",
        "http_like_status": 404,
    },
    "E_SCREENSHOT_DECODE": {
        "message": "截图无法解码为受支持的 PNG 图像",
        "http_like_status": 422,
    },
    "E_COMPONENT_INVALID": {
        "message": "组件记录缺少必需字段或字段类型错误",
        "http_like_status": 422,
    },
    "E_EMPTY_LAYOUT": {
        "message": "组件版式为空或没有有效元素",
        "http_like_status": 422,
    },
    "E_LAYOUT_INVALID": {
        "message": "组件版式元素坐标不合法",
        "http_like_status": 422,
    },
    "E_INDEX_EMPTY": {
        "message": "没有可用于检索的有效组件",
        "http_like_status": 503,
    },
    "E_UNSUPPORTED_ROUTE": {
        "message": "请求包含未知召回路径",
        "http_like_status": 400,
    },
}


@dataclass
class BusinessError(Exception):
    code: str
    message: str
    trace_id: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)

    def to_dict(self) -> dict[str, Any]:
        catalog = ERROR_CATALOG.get(self.code, {})
        return {
            "code": self.code,
            "message": self.message or catalog.get("message", self.code),
            "trace_id": self.trace_id,
            "retryable": False,
            "details": _json_safe(self.details),
        }


def business_error(
    code: str,
    message: str | None = None,
    trace_id: str = "",
    **details: Any,
) -> BusinessError:
    catalog = ERROR_CATALOG.get(code, {})
    return BusinessError(
        code=code,
        message=message or str(catalog.get("message", code)),
        trace_id=trace_id,
        details=details,
    )


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
