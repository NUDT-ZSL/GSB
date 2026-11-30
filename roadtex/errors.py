"""Structured business errors used by every entry point."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class RoadTexError(Exception):
    code: str
    message: str
    files: list[str] = field(default_factory=list)
    field_name: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        location = f" [{', '.join(self.files)}]" if self.files else ""
        return f"{self.code}: {self.message}{location}"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "files": list(self.files),
            },
        }
        if self.field_name is not None:
            payload["error"]["field"] = self.field_name
        if self.details:
            payload["error"]["details"] = self.details
        return payload


def fail(
    code: str,
    message: str,
    *,
    files: list[str] | None = None,
    field: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    raise RoadTexError(
        code=code,
        message=message,
        files=[] if files is None else files,
        field_name=field,
        details={} if details is None else details,
    )
