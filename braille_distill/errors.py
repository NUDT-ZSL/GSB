"""Business error codes used by the offline distillation CLI."""

from __future__ import annotations


class BusinessError(Exception):
    """Base class for errors that map to stable business error codes."""

    code = "BD-000"

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class RunNotFoundError(BusinessError):
    code = "BD-101"


class RunIdMissingError(BusinessError):
    code = "BD-102"


class RecordIncompleteError(BusinessError):
    code = "BD-103"


class ConfigError(BusinessError):
    code = "BD-201"


class AdapterLibraryError(BusinessError):
    code = "BD-202"


class QuantizationPolicyError(BusinessError):
    code = "BD-301"


ERROR_CODES = {
    "BD-101": "运行标识不存在或运行目录缺失",
    "BD-102": "缺少运行标识，无法读取运行记录",
    "BD-103": "运行记录不完整，拒绝读取并要求重跑",
    "BD-201": "配置文件缺失或字段非法",
    "BD-202": "适配器库文件缺失或校验失败",
    "BD-301": "量化退化策略不受支持",
}


def error_payload(error: BusinessError) -> dict:
    """Convert a business error to a JSON-serializable payload."""
    return {
        "ok": False,
        "error_code": error.code,
        "error_message": error.message,
        "details": error.details,
    }


__all__ = [
    "BusinessError",
    "RunNotFoundError",
    "RunIdMissingError",
    "RecordIncompleteError",
    "ConfigError",
    "AdapterLibraryError",
    "QuantizationPolicyError",
    "ERROR_CODES",
    "error_payload",
]
