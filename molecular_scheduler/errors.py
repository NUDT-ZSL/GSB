from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class SchedulerError(Exception):
    """Base class for scheduler kernel and interface errors."""


class NormalizationError(SchedulerError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        job_id: str | None = None,
        node_id: str | None = None,
        field_name: str | None = None,
        value: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.job_id = job_id
        self.node_id = node_id
        self.field_name = field_name
        self.value = value


@dataclass
class ValidationIssue:
    code: str
    message: str
    severity: str = "error"
    job_id: str | None = None
    node_id: str | None = None
    field_name: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "job_id": self.job_id,
            "node_id": self.node_id,
            "field": self.field_name,
            "detail": self.detail,
        }
