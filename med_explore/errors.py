"""Stable error objects used by the kernel and its CLI."""

from __future__ import annotations

from typing import Any


class KernelError(Exception):
    """An input/configuration error carrying a stable ``E_`` code."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            result["details"] = self.details
        return result


class ConfigError(KernelError):
    """Raised when the engine cannot start because configuration is invalid."""


def as_error(code: str, message: str, **details: Any) -> dict[str, Any]:
    return KernelError(code, message, **details).as_dict()
