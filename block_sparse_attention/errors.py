"""Business errors used by the CLI and public API."""

from __future__ import annotations

from typing import Any

E_BAD_CONFIG = "E_BAD_CONFIG"


class BusinessError(Exception):
    """An error that can be serialized into the result JSON."""

    code = "E_BUSINESS"

    def __init__(self, message: str, *, field: str | None = None, **details: Any):
        super().__init__(message)
        self.message = message
        self.field = field
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.field is not None:
            error["field"] = self.field
        if self.details:
            error["details"] = self.details
        return error


class ConfigError(BusinessError):
    """Invalid configuration. The public business code is E_BAD_CONFIG."""

    code = E_BAD_CONFIG

    def __init__(self, field: str, message: str, **details: Any):
        super().__init__(message, field=field, **details)
