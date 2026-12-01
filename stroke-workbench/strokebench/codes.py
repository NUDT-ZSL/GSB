"""Business error codes shared by the pipeline and the CLI."""

from __future__ import annotations

from typing import Any


class BusinessError(Exception):
    """A controlled, reportable business failure.

    ``code`` is one of ``E_EDIT`` / ``E_SPACING`` / ``E_SNAPSHOT``.
    ``details`` is JSON-serialisable context (conflict fields, pairs, index).
    """

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"business_code": self.code, "message": self.message, **self.details}


def edit_error(message: str, **details: Any) -> BusinessError:
    return BusinessError("E_EDIT", message, details)


def spacing_error(message: str, **details: Any) -> BusinessError:
    return BusinessError("E_SPACING", message, details)


def snapshot_error(message: str, **details: Any) -> BusinessError:
    return BusinessError("E_SNAPSHOT", message, details)
