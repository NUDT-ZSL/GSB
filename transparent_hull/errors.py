"""Structured validation errors used by the inspection pipeline."""

from __future__ import annotations

from typing import Any


class SceneValidationError(Exception):
    """A deterministic, machine-readable scene validation failure."""

    def __init__(self, code: str, message: str, **context: Any) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.context = context

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            **self.context,
        }
