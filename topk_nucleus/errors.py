"""Structured business errors used by both the API and the CLI."""

from __future__ import annotations

import math
from typing import Any


def _json_safe(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


class OperatorError(Exception):
    """An expected input or execution error with a stable business code."""

    def __init__(
        self,
        code: str,
        message: str,
        location: str,
        **details: Any,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.location = location
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "location": self.location,
            "details": _json_safe(self.details),
        }

    def to_envelope(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "status": "error",
            "error": self.to_dict(),
        }
