"""Structured errors returned by the simulator."""

from __future__ import annotations

from typing import Any


class HarborError(Exception):
    """An error with a stable machine-readable code and diagnosis details."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        path: str | None = None,
        source_unit: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.source_unit = source_unit
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        error: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.path is not None:
            error["path"] = self.path
        if self.source_unit is not None:
            error["source_unit"] = self.source_unit
        if self.details:
            error["details"] = self.details
        return {"ok": False, "error": error}


def schema_error(
    message: str,
    *,
    path: str | None = None,
    source_unit: str | None = None,
    details: dict[str, Any] | None = None,
) -> HarborError:
    return HarborError(
        "E_SCHEMA",
        message,
        path=path,
        source_unit=source_unit,
        details=details,
    )
