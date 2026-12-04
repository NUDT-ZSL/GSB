"""Business error codes for the gate savepoint adjudication kernel.

All kernel rejections carry a stable business code. The savepoint-specific
rejections required by the task use ``E_SAVEPOINT`` and never mutate the live
savepoint stack, lock set or data.
"""

from __future__ import annotations

from typing import Any


E_SAVEPOINT = "E_SAVEPOINT"
E_SCRIPT = "E_SCRIPT"
E_INPUT = "E_INPUT"
E_LOCK_CONFLICT = "E_LOCK_CONFLICT"
E_VALIDATION = "E_VALIDATION"
E_REFERENCE_MISMATCH = "E_REFERENCE_MISMATCH"
E_INTERNAL = "E_INTERNAL"


class GateKernelError(Exception):
    """Base class for all expected kernel failures."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        step_id: str | None = None,
        offset: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.step_id = step_id
        self.offset = offset
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.step_id is not None:
            payload["step_id"] = self.step_id
        if self.offset is not None:
            payload["offset"] = self.offset
        if self.details:
            payload["details"] = self.details
        return payload


class SavepointError(GateKernelError):
    """Raised for illegal nesting, duplicate/missing/rolled-back savepoints."""

    def __init__(self, message: str, *, reason: str, **kwargs: Any) -> None:
        details = kwargs.pop("details", None) or {}
        details.setdefault("reason", reason)
        super().__init__(E_SAVEPOINT, message, details=details, **kwargs)
        self.reason = reason


class ScriptError(GateKernelError):
    def __init__(self, message: str, *, reason: str = "SCRIPT_INVALID", **kwargs: Any) -> None:
        details = kwargs.pop("details", None) or {}
        details.setdefault("reason", reason)
        super().__init__(E_SCRIPT, message, details=details, **kwargs)


class InputError(GateKernelError):
    def __init__(self, message: str, *, reason: str = "INPUT_NOT_FOUND", **kwargs: Any) -> None:
        details = kwargs.pop("details", None) or {}
        details.setdefault("reason", reason)
        super().__init__(E_INPUT, message, details=details, **kwargs)


class InjectedFailure(GateKernelError):
    """A failure injected at a configured injection point."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        injection_id: str,
        step_id: str,
        offset: int,
        target_savepoint: str | None = None,
        reason_code: str | None = None,
    ) -> None:
        super().__init__(
            code,
            message,
            step_id=step_id,
            offset=offset,
            details={
                "injection_id": injection_id,
                "reason_code": reason_code,
                "target_savepoint": target_savepoint,
            },
        )
        self.injection_id = injection_id
        self.target_savepoint = target_savepoint
