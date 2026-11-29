from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PipelineError(Exception):
    """A machine-readable failure with a stable code and field location."""

    code: str
    field: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.code} at {self.field}: {self.message}"

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "field": self.field,
            "message": self.message,
        }
        if self.details:
            payload["details"] = self.details
        return payload


class KernelFormatError(PipelineError):
    """Kernel metadata is malformed but the rest of the run may continue."""

