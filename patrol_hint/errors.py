"""Business-level sample rejection errors with stable machine codes."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any


STEP_GAP = "STEP_GAP"
OUT_OF_BOUNDS = "OUT_OF_BOUNDS"
UNKNOWN_CHANNEL = "UNKNOWN_CHANNEL"
INVALID_INPUT = "INVALID_INPUT"
DUPLICATE_TARGET = "DUPLICATE_TARGET"
PAIRING_MISMATCH = "PAIRING_MISMATCH"


@dataclass
class BusinessError(ValueError):
    """A deterministic, reportable rejection of one level sample."""

    code: str
    message: str
    step: int | None = None
    field: str | None = None
    details: dict[str, Any] = dataclass_field(default_factory=dict)

    def __str__(self) -> str:
        location = f" at step {self.step}" if self.step is not None else ""
        return f"[{self.code}] {self.message}{location}"

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": False,
            "code": self.code,
            "error_code": self.code,
            "message": self.message,
        }
        if self.step is not None:
            result["step"] = self.step
        if self.field is not None:
            result["field"] = self.field
        if self.details:
            result["details"] = self.details
        return result
