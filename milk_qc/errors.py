"""Business errors with stable, machine-readable codes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


ERROR_CODES = {
    "MILK-QA-1001": "missing_valid_mask",
    "MILK-QA-1002": "mask_length_mismatch",
    "MILK-QA-1003": "invalid_mask_value",
    "MILK-QA-1004": "non_finite_reading",
    "MILK-QA-1005": "missing_readings",
    "MILK-QA-1006": "invalid_input_structure",
    "MILK-QA-1007": "duplicate_segment_id",
    "MILK-QA-2001": "input_file_not_found",
    "MILK-QA-3001": "invalid_configuration",
}


@dataclass(eq=False)
class MilkQcError(Exception):
    """An expected input/configuration error rather than a programming defect."""

    code: str
    message: str
    segment_id: str | None = None
    field_name: str | None = None
    index: int | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.code not in ERROR_CODES:
            raise ValueError(f"unknown business error code: {self.code}")
        super().__init__(f"{self.code}: {self.message}")

    @property
    def name(self) -> str:
        return ERROR_CODES[self.code]

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "name": self.name,
            "message": self.message,
        }
        if self.segment_id is not None:
            payload["segment_id"] = self.segment_id
        if self.field_name is not None:
            payload["field"] = self.field_name
        if self.index is not None:
            payload["index"] = self.index
        if self.details:
            payload["details"] = self.details
        return payload

    def to_report(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "ok": False,
            "error": self.to_dict(),
        }


def fail(
    code: str,
    message: str,
    *,
    segment_id: str | None = None,
    field_name: str | None = None,
    index: int | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    raise MilkQcError(
        code=code,
        message=message,
        segment_id=segment_id,
        field_name=field_name,
        index=index,
        details=details or {},
    )


__all__ = ["ERROR_CODES", "MilkQcError", "fail"]
