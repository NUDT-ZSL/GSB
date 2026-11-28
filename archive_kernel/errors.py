from __future__ import annotations

from typing import Any


class KernelError(Exception):
    """A business error with a stable, machine-readable code."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        query: str | None = None,
        field: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.query = query
        self.field = field
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "query": self.query,
            "field": self.field,
            "details": self.details,
        }

    def __str__(self) -> str:
        parts = [f"{self.code}: {self.message}"]
        if self.query is not None:
            parts.append(f"query={self.query}")
        if self.field is not None:
            parts.append(f"field={self.field}")
        return " | ".join(parts)
