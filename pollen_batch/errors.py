"""Structured, JSON-serializable error records."""

from __future__ import annotations

from dataclasses import dataclass, field as dataclass_field
from typing import Any


@dataclass
class ErrorRecord:
    code: str
    message: str
    sample_id: str | None = None
    field: str | None = None
    source_index: int | None = None
    details: dict[str, Any] = dataclass_field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.sample_id is not None:
            result["sample_id"] = self.sample_id
        if self.field is not None:
            result["field"] = self.field
        if self.source_index is not None:
            result["source_index"] = self.source_index
        if self.details:
            result["details"] = self.details
        return result


def error(
    code: str,
    message: str,
    *,
    sample_id: str | None = None,
    field: str | None = None,
    source_index: int | None = None,
    **details: Any,
) -> ErrorRecord:
    return ErrorRecord(
        code=code,
        message=message,
        sample_id=sample_id,
        field=field,
        source_index=source_index,
        details=details,
    )
