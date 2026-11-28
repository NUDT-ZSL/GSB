"""Business errors and stable process exit codes."""

from __future__ import annotations

from typing import Any


EXIT_OK = 0
EXIT_MISSING_MEMBERSHIP = 10
EXIT_TIME_OUT_OF_RANGE = 11
EXIT_UNKNOWN_CONSTELLATION = 12
EXIT_TIME_REVERSED = 13
EXIT_INVALID_INPUT = 14
EXIT_IO = 15
EXIT_INCREMENTAL_MISMATCH = 20
EXIT_REFERENCE_MISMATCH = 21
EXIT_INTERNAL = 99


class GuideError(Exception):
    """An expected business failure that can be serialized for diagnostics."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        exit_code: int,
        step: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code
        self.step = step
        self.details = details or {}
        self.partial: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "business_code": self.code,
            "exit_code": self.exit_code,
            "message": self.message,
            "step": self.step,
            "details": self.details,
        }


def input_error(message: str, *, step: int | None = None, details: dict[str, Any] | None = None) -> GuideError:
    return GuideError(
        "E_INVALID_INPUT",
        message,
        exit_code=EXIT_INVALID_INPUT,
        step=step,
        details=details,
    )
