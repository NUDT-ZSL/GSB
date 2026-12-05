from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


BUSINESS_CODES = {
    "E_INPUT_NOT_FOUND": 2,
    "E_INPUT_JSON": 3,
    "E_EVENT_SCHEMA": 20,
    "E_BUCKET_ID_GAP": 21,
    "E_BUCKET_UNKNOWN_LAYER": 22,
    "E_BUCKET_OVERLAP": 23,
    "E_BUCKET_COVERAGE": 24,
    "E_BUCKET_SIZE_MISMATCH": 25,
    "E_GRAD_MISSING": 26,
    "E_EVENT_LAYER_SET": 27,
    "E_INVALID_NUMBER": 28,
    "E_HISTORY": 29,
    "E_REPLAY_MISMATCH": 30,
    "E_SCHEME": 31,
}


@dataclass
class ValidationIssue:
    code: str
    message: str
    affected_buckets: list[int] = field(default_factory=list)
    affected_steps: list[int] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def business_code(self) -> int:
        return BUSINESS_CODES.get(self.code, 1)

    def as_dict(self) -> dict[str, Any]:
        return {
            "business_code": self.business_code,
            "code": self.code,
            "message": self.message,
            "affected": {
                "buckets": self.affected_buckets,
                "steps": self.affected_steps,
            },
            **({"details": self.details} if self.details else {}),
        }


class BusinessError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        affected_buckets: list[int] | None = None,
        affected_steps: list[int] | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.issue = ValidationIssue(
            code=code,
            message=message,
            affected_buckets=affected_buckets or [],
            affected_steps=affected_steps or [],
            details=details or {},
        )

    @property
    def business_code(self) -> int:
        return self.issue.business_code

