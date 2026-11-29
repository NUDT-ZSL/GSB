from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ErrorRecord:
    code: str
    message: str
    path: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.path:
            result["path"] = self.path
        if self.details:
            result["details"] = self.details
        return result


class ProjectValidationError(Exception):
    def __init__(self, errors: list[ErrorRecord]):
        super().__init__("; ".join(f"{e.code}: {e.message}" for e in errors))
        self.errors = errors


class RevisionValidationError(ProjectValidationError):
    pass


class InputFileError(Exception):
    pass

