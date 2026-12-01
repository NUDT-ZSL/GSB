"""Typed errors carrying the task's machine-readable error codes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from . import SCHEMA_ERROR, SNAPSHOT_ERROR


class BrushDepthError(Exception):
    """Base class for all pipeline errors."""

    code = "E_ERROR"
    exit_code = 1

    def __init__(self, message: str, *, sample_id: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.sample_id = sample_id

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "sample_id": self.sample_id}


@dataclass
class SchemaIssue:
    """A single schema/validation conflict."""

    field: str
    message: str

    def to_dict(self) -> dict:
        return {"field": self.field, "message": self.message}


class SchemaError(BrushDepthError):
    """Raised when a sample directory fails the field/size contract (E_SCHEMA)."""

    code = SCHEMA_ERROR
    exit_code = 2

    def __init__(
        self,
        message: str,
        *,
        sample_id: str | None = None,
        issues: Sequence[SchemaIssue] | None = None,
    ) -> None:
        super().__init__(message, sample_id=sample_id)
        self.issues = list(issues or [])

    def to_dict(self) -> dict:
        data = super().to_dict()
        data["fields"] = [issue.field for issue in self.issues]
        data["issues"] = [issue.to_dict() for issue in self.issues]
        return data


class SnapshotError(BrushDepthError):
    """Raised when a re-run snapshot does not match the first record (E_SNAP)."""

    code = SNAPSHOT_ERROR
    exit_code = 4

    def __init__(self, message: str, *, mismatches: Sequence[dict] | None = None) -> None:
        super().__init__(message)
        self.mismatches = list(mismatches or [])

    def to_dict(self) -> dict:
        data = super().to_dict()
        data["mismatches"] = self.mismatches
        return data
