"""Typed business errors with stable machine-readable codes."""

from __future__ import annotations

from typing import Any


class PotteryError(Exception):
    """Base class for errors that should be reported as business failures."""

    default_code = "POTTERY_ERROR"
    default_exit_code = 2

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        exit_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.details = details or {}
        self.exit_code = self.default_exit_code if exit_code is None else exit_code

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": "error",
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


class InputSchemaError(PotteryError):
    default_code = "INPUT_SCHEMA_ERROR"


class CooccurrenceAlignmentError(PotteryError):
    default_code = "COOCCURRENCE_ALIGNMENT_ERROR"


class InvalidMatrixError(PotteryError):
    default_code = "INVALID_MATRIX_ERROR"


class RankDimensionError(PotteryError):
    default_code = "RANK_EXCEEDS_DIMENSION"


class InvalidRankSequenceError(PotteryError):
    default_code = "INVALID_RANK_SEQUENCE"


class InvalidClusterRangeError(PotteryError):
    default_code = "INVALID_CLUSTER_RANGE"
