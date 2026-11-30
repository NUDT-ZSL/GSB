"""Business errors used by the inference deployment path."""

from __future__ import annotations

from typing import Any


ERR_INVALID_RANK = "SLR-1001"
ERR_SHAPE_MISMATCH = "SLR-1002"
ERR_AXIS_INVALID = "SLR-1003"
ERR_AFFINE_MISMATCH = "SLR-1004"
ERR_CONFIG_INVALID = "SLR-2001"
ERR_INPUT_NONFINITE = "SLR-3001"
ERR_INPUT_DEGENERATE = "SLR-3002"
ERR_REPORT_CONFLICT = "SLR-4001"


class BusinessError(ValueError):
    """A deterministic, machine-readable deployment error."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }
