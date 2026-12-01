"""Business and schema errors with machine-readable payloads."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BusinessError(Exception):
    code: str
    message: str
    missing: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        Exception.__init__(self, self.message)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
            },
        }
        error = payload["error"]
        if self.missing:
            error["missing"] = list(self.missing)
        if self.details:
            error["details"] = dict(self.details)
        return payload


class QueryError(BusinessError):
    def __init__(
        self,
        message: str,
        *,
        missing: list[str] | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="E_QUERY",
            message=message,
            missing=list(missing or []),
            details=dict(details or {}),
        )


class SchemaError(BusinessError):
    def __init__(
        self,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="E_SCHEMA",
            message=message,
            missing=[],
            details=dict(details or {}),
        )
