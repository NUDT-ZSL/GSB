"""Deterministic business and execution errors."""

from __future__ import annotations

from typing import Any


class TxManagerError(Exception):
    """An error with a stable machine-readable code."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        step_id: str | None = None,
        details: dict[str, Any] | None = None,
        recoverable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.step_id = step_id
        self.details = details or {}
        self.recoverable = recoverable

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "recoverable": self.recoverable,
        }
        if self.step_id is not None:
            result["step_id"] = self.step_id
        if self.details:
            result["details"] = self.details
        return result


class SavepointError(TxManagerError):
    """A violation of savepoint stack semantics."""


class LockError(TxManagerError):
    """A lock request was refused or referred to an unknown lock."""


class CursorError(TxManagerError):
    """A cursor operation referred to an invalid cursor."""


class ScriptError(TxManagerError):
    """The transaction script is malformed."""


class ValidationError(TxManagerError):
    """A script assertion failed."""


class InjectedFailure(TxManagerError):
    """A failure deliberately injected by the test case."""


# Stable business codes used by the command line report and tests.
SAVEPOINT_DUPLICATE = "SAVEPOINT_DUPLICATE"
SAVEPOINT_NOT_FOUND = "SAVEPOINT_NOT_FOUND"
SAVEPOINT_RELEASED = "SAVEPOINT_RELEASED"
CURSOR_NOT_FOUND = "CURSOR_NOT_FOUND"
CURSOR_EXISTS = "CURSOR_EXISTS"
LOCK_CONFLICT = "LOCK_CONFLICT"
LOCK_NOT_HELD = "LOCK_NOT_HELD"
INVALID_SCRIPT = "INVALID_SCRIPT"
VALIDATION_FAILED = "VALIDATION_FAILED"
INJECTED_FAILURE = "INJECTED_FAILURE"
CHECKPOINT_MISMATCH = "CHECKPOINT_MISMATCH"
SQLITE_ERROR = "SQLITE_ERROR"
INTERNAL_ERROR = "INTERNAL_ERROR"
