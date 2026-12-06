"""Business errors with stable machine-readable codes."""

from __future__ import annotations


class PQRetrievalError(Exception):
    """Base class for all kernel business errors."""

    business_code = "E_PQ_RETRIEVAL"

    def __init__(self, message: str, details: dict | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict:
        return {
            "business_code": self.business_code,
            "message": self.message,
            "details": self.details,
        }


class DimensionSegmentError(PQRetrievalError):
    """Feature dimension is not divisible by the configured segment count."""

    business_code = "E_DIM_NOT_DIVISIBLE"

    def __init__(self, dimension: int, segments: int) -> None:
        width, remainder = divmod(int(dimension), int(segments))
        details = {
            "dimension": int(dimension),
            "segments": int(segments),
            "width_if_divisible": width,
            "remainder": remainder,
        }
        message = (
            f"特征维度 {dimension} 不能被段数 {segments} 整除；"
            f"余数为 {remainder}，请调整维度或段数。"
        )
        super().__init__(message, details=details)


class ConfigValidationError(PQRetrievalError):
    business_code = "E_CONFIG_INVALID"


class BatchNotFoundError(PQRetrievalError):
    business_code = "E_BATCH_NOT_FOUND"


class SampleDataError(PQRetrievalError):
    business_code = "E_SAMPLE_DATA_INVALID"
