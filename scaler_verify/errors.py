"""Structured business errors with stable error codes."""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Dict, List


E_UNKNOWN_VERSION = "E_UNKNOWN_VERSION"
E_MISSING_FIELD = "E_MISSING_FIELD"
E_LIMITS_INVERTED = "E_LIMITS_INVERTED"
E_INVALID_VALUE = "E_INVALID_VALUE"
E_DUPLICATE_SERVICE = "E_DUPLICATE_SERVICE"
E_BAD_METRIC_SERIES = "E_BAD_METRIC_SERIES"


@dataclass
class FieldError:
    """One structured validation error."""

    code: str
    file: str
    field_path: str
    message: str
    raw_value: Any = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class DeclarationError(Exception):
    """Raised when one or more declaration files fail validation.

    Carries the full structured error list; the CLI renders it and aborts
    before any replay happens.
    """

    def __init__(self, errors: List[FieldError]):
        self.errors = errors
        super().__init__(
            "; ".join(f"{e.file}:{e.field_path}:{e.code}" for e in errors)
        )

    def to_dict(self) -> Dict[str, Any]:
        return {"errors": [e.to_dict() for e in self.errors]}
