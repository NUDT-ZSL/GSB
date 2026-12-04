"""Stable business error codes and structured error envelopes."""

from __future__ import annotations

from typing import Any


class BusinessError(Exception):
    """A deterministic, locatable kernel error.

    ``details`` may contain already parsed records so callers can preserve
    partial parsing results instead of silently overwriting them.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        parsed_entries: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        if parsed_entries is not None:
            self.details["parsed_entries"] = parsed_entries

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


E_INPUT_NOT_FOUND = "E_INPUT_NOT_FOUND"
E_INPUT_JSON_INVALID = "E_INPUT_JSON_INVALID"
E_MANIFEST_DUPLICATE_SHARD = "E_MANIFEST_DUPLICATE_SHARD"
E_SEQ_REGRESSION = "E_SEQ_REGRESSION"
E_DIGEST_LENGTH_INVALID = "E_DIGEST_LENGTH_INVALID"
E_TERMINAL_REFERENCE_INVALID = "E_TERMINAL_REFERENCE_INVALID"
E_POLICY_INVALID = "E_POLICY_INVALID"
E_BANDWIDTH_INVALID = "E_BANDWIDTH_INVALID"
E_SHARD_EXCEEDS_BANDWIDTH = "E_SHARD_EXCEEDS_BANDWIDTH"
E_BUDGET_INVALID = "E_BUDGET_INVALID"
E_BUDGET_OVER_LIMIT = "E_BUDGET_OVER_LIMIT"
E_BUDGET_EXHAUSTED = "E_BUDGET_EXHAUSTED"
E_DEPENDENCY_CYCLE = "E_DEPENDENCY_CYCLE"
E_DEPENDENCY_SOURCE_UNKNOWN = "E_DEPENDENCY_SOURCE_UNKNOWN"
E_CHECKPOINT_TRUNCATED = "E_CHECKPOINT_TRUNCATED"
E_CHECKPOINT_VERSION_MISMATCH = "E_CHECKPOINT_VERSION_MISMATCH"
E_CHECKPOINT_INVALID = "E_CHECKPOINT_INVALID"
E_STATE_INCONSISTENT = "E_STATE_INCONSISTENT"
E_INTERNAL = "E_INTERNAL"
E_DIGEST_MISMATCH = "E_DIGEST_MISMATCH"
E_SHARD_TRANSFER_MISSING = "E_SHARD_TRANSFER_MISSING"
E_RUNTIME_INCOMPLETE = "E_RUNTIME_INCOMPLETE"


def business_error(code: str, message: str, **kwargs: Any) -> BusinessError:
    return BusinessError(code, message, **kwargs)
