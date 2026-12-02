from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FieldError:
    path: str
    code: int
    message: str
    value: Any = None

    def to_dict(self) -> dict[str, Any]:
        item: dict[str, Any] = {
            "path": self.path,
            "code": self.code,
            "message": self.message,
        }
        if self.value is not None:
            item["value"] = self.value
        return item


class ValidationError(Exception):
    def __init__(self, message: str, field_errors: list[FieldError], business_code: int):
        super().__init__(message)
        self.message = message
        self.field_errors = field_errors
        self.business_code = business_code

    def to_payload(self) -> dict[str, Any]:
        return {
            "ok": False,
            "business_code": self.business_code,
            "error": {
                "code": "INPUT_VALIDATION_FAILED",
                "message": self.message,
                "field_errors": [item.to_dict() for item in self.field_errors],
            },
        }


class InputError(Exception):
    def __init__(self, message: str, business_code: int = 1201):
        super().__init__(message)
        self.message = message
        self.business_code = business_code
