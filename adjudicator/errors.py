"""Distinguishable business error codes and process exit codes.

Every input/contract failure is raised as :class:`BusinessError` carrying a
stable string business code and a distinct process exit code.  The CLI catches
these, prints a readable Chinese diagnostic and terminates without touching any
previous window's scaler state or counters (each run is a fresh process and a
fresh engine).
"""

from __future__ import annotations


class BizCode:
    DATA_MISSING = "BIZ_DATA_MISSING"
    FORMAT_INVALID = "BIZ_FORMAT_INVALID"
    SEED_OUT_OF_RANGE = "BIZ_SEED_OUT_OF_RANGE"
    CHECK_FAILED = "BIZ_CHECK_FAILED"
    USAGE = "BIZ_USAGE"
    INTERNAL = "BIZ_INTERNAL"


# Distinct, stable process exit codes for the acceptance contract (requirement 8).
EXIT_CODE = {
    BizCode.DATA_MISSING: 2,
    BizCode.FORMAT_INVALID: 3,
    BizCode.SEED_OUT_OF_RANGE: 4,
    BizCode.CHECK_FAILED: 5,
    BizCode.USAGE: 64,
    BizCode.INTERNAL: 70,
}


class BusinessError(Exception):
    """Error with a stable business code, exit code and readable diagnostic."""

    def __init__(self, code: str, message: str, details: dict | None = None,
                 **extra):
        self.code = code
        self.exit_code = EXIT_CODE.get(code, 70)
        self.message = message
        merged = dict(details or {})
        merged.update(extra)
        self.details = merged
        super().__init__(f"[{code}] {message}")


def fail(code: str, message: str, **details) -> "BusinessError":
    return BusinessError(code, message, details)
