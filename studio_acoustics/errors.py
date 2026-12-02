from __future__ import annotations

from typing import Any


class DesignValidationError(ValueError):
    """A business validation error carrying a stable code and field path."""

    def __init__(
        self,
        code: str,
        field: str,
        message: str,
        details: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.field = field
        self.message = message
        self.details = details or []

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "error_code": self.code,
            "field": self.field,
            "message": self.message,
        }
        if self.details:
            body["details"] = self.details
        return body

    def response(self) -> dict[str, Any]:
        return {
            "status": "error",
            "ok": False,
            "error_code": self.code,
            "field": self.field,
            "message": self.message,
            **({"details": self.details} if self.details else {}),
        }


def validation_error(
    code: str,
    field: str,
    message: str,
    details: list[dict[str, str]] | None = None,
) -> DesignValidationError:
    return DesignValidationError(code, field, message, details)
