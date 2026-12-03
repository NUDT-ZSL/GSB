"""Business errors with stable, report-friendly codes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BusinessError(Exception):
    """An expected failure that must be written to a structured report."""

    code: str
    message: str
    context: dict[str, Any] = field(default_factory=dict)
    bad_records: list[dict[str, Any]] = field(default_factory=list)

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "context": self.context,
        }
        if self.bad_records:
            payload["bad_records"] = self.bad_records
        return payload

