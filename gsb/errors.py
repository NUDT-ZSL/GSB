from __future__ import annotations

from typing import Any


def make_error(
    code: str,
    message: str,
    field: str,
    *,
    location: str | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    location = location or field
    return {
        "code": code,
        "message": message,
        "field": field,
        "location": location,
        "details": details or {},
    }


class BusinessError(Exception):
    """An error that is safe and useful to return to an API caller."""

    def __init__(
        self,
        errors: list[dict[str, Any]] | dict[str, Any],
        *,
        status_code: int = 422,
    ) -> None:
        if isinstance(errors, dict):
            errors = [errors]
        self.errors = errors
        self.status_code = status_code
        self.primary = errors[0] if errors else make_error(
            "UNKNOWN_ERROR", "unknown business error", "project"
        )
        super().__init__(self.primary["message"])

    @property
    def code(self) -> str:
        return str(self.primary["code"])

    @property
    def field(self) -> str:
        return str(self.primary.get("field", ""))

    def as_payload(self) -> dict[str, Any]:
        primary = self.primary
        error_body = {
            "code": primary.get("code", "UNKNOWN_ERROR"),
            "message": primary.get("message", "unknown business error"),
            "field": primary.get("field", ""),
            "location": primary.get("location", primary.get("field", "")),
            "details": primary.get("details", {}),
            "errors": self.errors,
        }
        return {
            "error": error_body,
            "code": error_body["code"],
            "error_code": error_body["code"],
            "message": error_body["message"],
            "field": error_body["field"],
            "location": error_body["location"],
            "details": error_body["details"],
            "errors": self.errors,
        }
