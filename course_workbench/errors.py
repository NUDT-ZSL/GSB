"""Business error model and stable integer exit-code mapping."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


ERROR_NAMES = {
    1001: "EMPTY_REQUEST",
    1002: "COURSE_MISSING_FIELD",
    1003: "PREREQUISITE_CYCLE",
    1004: "DUPLICATE_COURSE_ID",
    1005: "REQUEST_MISSING_FIELD",
    1006: "INVALID_JSON",
}


EXIT_CODES = {
    1001: 10,
    1002: 11,
    1003: 12,
    1004: 13,
    1005: 14,
    1006: 15,
}


@dataclass
class BusinessError:
    code: int
    message: str
    scope: str
    request_id: Optional[str] = None
    course_id: Optional[str] = None
    isolated: bool = True
    details: Dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return ERROR_NAMES.get(self.code, "UNKNOWN_BUSINESS_ERROR")

    def to_dict(self) -> dict:
        payload = {
            "code": self.code,
            "name": self.name,
            "scope": self.scope,
            "message": self.message,
            "isolated": self.isolated,
        }
        if self.request_id is not None:
            payload["request_id"] = self.request_id
        if self.course_id is not None:
            payload["course_id"] = self.course_id
        if self.details:
            payload["details"] = self.details
        return payload


class FatalInputError(Exception):
    """Raised when a whole sample set cannot be used."""

    def __init__(self, code: int, message: str, details: Optional[dict] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def aggregate_exit_code(errors: List[BusinessError]) -> int:
    if not errors:
        return 0
    codes = {error.code for error in errors}
    if len(codes) > 1:
        return 20
    code = next(iter(codes))
    return EXIT_CODES.get(code, 21)


def error_payload(errors: List[BusinessError], fatal: Optional[FatalInputError] = None) -> dict:
    payload_errors = [error.to_dict() for error in errors]
    if fatal is not None:
        payload_errors.append(
            {
                "code": fatal.code,
                "name": ERROR_NAMES.get(fatal.code, "UNKNOWN_BUSINESS_ERROR"),
                "scope": "pipeline",
                "message": fatal.message,
                "isolated": False,
                "details": fatal.details,
            }
        )
    code_counts: Dict[str, int] = {}
    for error in payload_errors:
        key = str(error["code"])
        code_counts[key] = code_counts.get(key, 0) + 1
    return {
        "schema_version": "1.0",
        "integer_error_codes": {
            str(number): name for number, name in sorted(ERROR_NAMES.items())
        },
        "count": len(payload_errors),
        "counts_by_code": dict(sorted(code_counts.items(), key=lambda item: int(item[0]))),
        "fatal": fatal is not None,
        "errors": payload_errors,
    }

