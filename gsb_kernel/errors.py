"""整数错误码与内核异常。

错误码同时写入结果 JSON 的 ``error_code`` 字段，并作为进程退出码。
"""

from __future__ import annotations

from typing import Any

ERR_OK = 0
ERR_INTERNAL = 1
ERR_PATH = 2
ERR_PARSE = 3
ERR_VALIDATION = 4
ERR_OUTPUT = 5

ERROR_NAMES = {
    ERR_OK: "OK",
    ERR_INTERNAL: "INTERNAL_ERROR",
    ERR_PATH: "INPUT_PATH_NOT_FOUND",
    ERR_PARSE: "INPUT_PARSE_ERROR",
    ERR_VALIDATION: "INPUT_VALIDATION_ERROR",
    ERR_OUTPUT: "OUTPUT_WRITE_ERROR",
}


class KernelError(Exception):
    """携带整数错误码的内核异常。"""

    def __init__(self, code: int, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.error_name = ERROR_NAMES.get(code, "UNKNOWN_ERROR")
        self.message = message
        self.details = details or {}

    def to_result(self) -> dict[str, Any]:
        return {
            "status": "error",
            "error_code": self.code,
            "error_name": self.error_name,
            "error": self.message,
            "details": self.details,
        }
