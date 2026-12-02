"""Structured business errors used by the pagination engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


ERROR_CURSOR_BAD_REQUEST = "E_CURSOR_BAD_REQUEST"


@dataclass
class BusinessError(Exception):
    code: str
    message: str
    conflict: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "error_code": self.code,
            "message": self.message,
            "conflict": self.conflict,
        }


def bad_request(
    message: str,
    *,
    request_id: str | None,
    request_index: int,
    line_no: int | None,
    field: str,
    previous_request_id: str | None = None,
) -> BusinessError:
    conflict = {
        "position": {
            "request_index": request_index,
            "line_no": line_no,
            "field": field,
        },
        "request_id": request_id,
        "previous_accepted_request_id": previous_request_id,
    }
    return BusinessError(
        code=ERROR_CURSOR_BAD_REQUEST,
        message=message,
        conflict=conflict,
    )
