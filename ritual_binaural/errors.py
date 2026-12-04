"""结构化业务错误：所有输入校验失败都携带稳定业务码，且不进入渲染。"""

from __future__ import annotations

from typing import Any


class BusinessError(Exception):
    """带业务码的领域错误。

    ``code`` 为稳定的字符串业务码（用于自动化验收断言），``details`` 携带
    可定位的上下文（文件、字段、越界值等）。
    """

    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        exit_code: int = 2,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details: dict[str, Any] = details or {}
        self.exit_code = exit_code

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }


# ---- 业务码字典（文档化，便于验收脚本匹配） ----
E_ROOM_FILE_NOT_FOUND = "E_ROOM_FILE_NOT_FOUND"
E_ROOM_INVALID_JSON = "E_ROOM_INVALID_JSON"
E_ROOM_SCHEMA_UNSUPPORTED = "E_ROOM_SCHEMA_UNSUPPORTED"
E_ROOM_DIMENSION_INVALID = "E_ROOM_DIMENSION_INVALID"
E_COORD_NOT_INTEGER = "E_COORD_NOT_INTEGER"
E_COORD_OUT_OF_BOUNDS = "E_COORD_OUT_OF_BOUNDS"
E_SURFACE_MISSING = "E_SURFACE_MISSING"
E_MATERIAL_UNREGISTERED = "E_MATERIAL_UNREGISTERED"
E_MATERIAL_COEFFICIENT_INVALID = "E_MATERIAL_COEFFICIENT_INVALID"
E_SAMPLE_RATE_MISMATCH = "E_SAMPLE_RATE_MISMATCH"
E_TRACK_NOT_FOUND = "E_TRACK_NOT_FOUND"
E_TRACK_LOAD_FAILED = "E_TRACK_LOAD_FAILED"
E_EVENTS_INVALID = "E_EVENTS_INVALID"
E_EVENT_SOURCE_UNKNOWN = "E_EVENT_SOURCE_UNKNOWN"
E_EVENT_TRACK_MISMATCH = "E_EVENT_TRACK_MISMATCH"
E_OVERRIDE_INVALID = "E_OVERRIDE_INVALID"
E_SNAPSHOT_NOT_FOUND = "E_SNAPSHOT_NOT_FOUND"
E_SNAPSHOT_INVALID_JSON = "E_SNAPSHOT_INVALID_JSON"
E_SNAPSHOT_VERSION_UNSUPPORTED = "E_SNAPSHOT_VERSION_UNSUPPORTED"
E_SNAPSHOT_FINGERPRINT_MISMATCH = "E_SNAPSHOT_FINGERPRINT_MISMATCH"
E_RENDER_FAILED = "E_RENDER_FAILED"
