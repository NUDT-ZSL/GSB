"""Stable error codes shared by the CLI and the accounting engine."""

from __future__ import annotations

from typing import Any

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_LOAD = 3
EXIT_INVALID = 4
EXIT_MEMORY = 5
EXIT_INTERNAL = 6


class PipelineError(Exception):
    """An expected user-facing error with a stable code and exit status."""

    def __init__(
        self,
        code: str,
        message: str,
        exit_code: int = EXIT_INVALID,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "exit_code": self.exit_code,
                "message": self.message,
                "details": self.details,
            },
        }


def issue(code: str, message: str, **details: Any) -> dict[str, Any]:
    """Create one machine-readable validation or feasibility issue."""

    payload: dict[str, Any] = {"code": code, "message": message, "details": details}
    payload.update(details)
    return payload
