"""Business error codes and typed exceptions.

Codes are stable strings so that operators and acceptance checks can key on
them instead of on free-form exception text.
"""

from __future__ import annotations

from typing import Any


class Code:
    # Input / schema problems (requirement 1)
    MISSING_COLUMN = "E1001_MISSING_REQUIRED_COLUMN"
    NUMERIC_INVALID = "E1002_NUMERIC_VALUE_INVALID"
    GROUP_MISSING = "E1003_GROUP_LABEL_MISSING"
    ID_BLANK = "E1004_RAW_ID_BLANK"
    MATRIX_NONFINITE = "E1005_FEATURE_MATRIX_NONFINITE"

    # Computation isolation (requirement 8)
    SHARD_ANOMALY = "E2001_SHARD_NUMERIC_ANOMALY"
    GROUP_FAILED = "E2002_GROUP_COMPUTATION_FAILED"
    NO_NEIGHBORS = "E2003_NO_USABLE_NEIGHBORS"

    # Configuration / persistence (requirements 5, 6)
    CONFIG_INVALID = "E3001_CONFIG_INVALID"
    BATCH_NOT_FOUND = "E3002_BATCH_NOT_FOUND"
    SNAPSHOT_NOT_FOUND = "E3003_SNAPSHOT_NOT_FOUND"
    SHARD_NOT_FOUND = "E3004_SHARD_NOT_FOUND"


class KernelError(Exception):
    """Expected, business-level failure carrying a stable error code."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}
