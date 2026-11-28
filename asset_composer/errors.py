"""Error types with stable, machine-readable locations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path, "message": self.message}


class ProjectValidationError(ValueError):
    """Raised after validating the whole document; no partial project is built."""

    def __init__(self, issues: Iterable[ValidationIssue]):
        self.issues = tuple(issues)
        super().__init__(
            "; ".join(f"{issue.path}: {issue.message}" for issue in self.issues)
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": False,
            "issues": [issue.to_dict() for issue in self.issues],
        }


class ProjectLoadError(ValueError):
    """Raised when a file is unreadable or is not valid JSON."""

    def __init__(self, message: str, path: str = "$"):
        self.path = path
        super().__init__(f"{path}: {message}")

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": False,
            "issues": [
                {
                    "code": "invalid_json",
                    "path": self.path,
                    "message": str(self),
                }
            ],
        }


class EventError(ValueError):
    """Raised when an event cannot be applied atomically."""

    def __init__(self, message: str, path: str = "$.event"):
        self.path = path
        super().__init__(f"{path}: {message}")

    def to_dict(self) -> dict[str, object]:
        return {
            "ok": False,
            "issues": [
                {
                    "code": "invalid_event",
                    "path": self.path,
                    "message": str(self),
                }
            ],
        }
