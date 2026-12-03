"""Business error types used by the catalog kernel."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class CatalogError(Exception):
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


class InputError(CatalogError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__("E_INPUT", message, details or {})


class CursorError(CatalogError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__("E_CURSOR", message, details or {})


class SourceError(CatalogError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__("E_SOURCE", message, details or {})


class RebuildRequired(CatalogError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__("E_REBUILD", message, details or {})
