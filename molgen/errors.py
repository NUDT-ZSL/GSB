"""Business errors and JSON-safe error responses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


E_INPUT_MISSING_FIELD = "E_INPUT_MISSING_FIELD"
E_INPUT_DUPLICATE_ATOM_ID = "E_INPUT_DUPLICATE_ATOM_ID"
E_INPUT_DUPLICATE_BOND = "E_INPUT_DUPLICATE_BOND"
E_INPUT_UNKNOWN_ATOM_REF = "E_INPUT_UNKNOWN_ATOM_REF"
E_INPUT_SELF_BOND = "E_INPUT_SELF_BOND"
E_INPUT_BAD_JSON = "E_INPUT_BAD_JSON"
E_INPUT_BAD_VALUE = "E_INPUT_BAD_VALUE"
E_PROPERTY_UNPARSABLE = "E_PROPERTY_UNPARSABLE"
E_PROPERTY_MISSING = "E_PROPERTY_MISSING"
E_PROPERTY_DUPLICATE = "E_PROPERTY_DUPLICATE"
E_FILE_NOT_FOUND = "E_FILE_NOT_FOUND"
E_IO = "E_IO"
E_DB = "E_DB"
E_NOT_FOUND = "E_NOT_FOUND"
E_INTERNAL = "E_INTERNAL"


@dataclass
class MolGenError(Exception):
    """An expected failure that can be serialized for the CLI."""

    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    exit_code: int = 2

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"

    def as_response(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }


def fail(code: str, message: str, **details: Any) -> None:
    raise MolGenError(code=code, message=message, details=details)
