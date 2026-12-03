"""Business error codes used across the workbench API and pipeline."""

from __future__ import annotations

from typing import Any


class BusinessError(Exception):
    """An expected, business-level rejection with a stable error code."""

    def __init__(
        self,
        code: str,
        message: str,
        http_status: int = 422,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}

    def to_payload(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }


# Mask / input validation codes.
E_MASK_FORMAT = "MASK_INVALID_FORMAT"
E_MASK_OVERLAP = "MASK_INTERVAL_OVERLAP"
E_MASK_REVERSED = "MASK_INTERVAL_REVERSED"
E_MASK_OUT_OF_RANGE = "MASK_FRAME_OUT_OF_RANGE"
E_PARAM_INVALID = "PARAM_INVALID"
E_REQUEST_INVALID = "REQUEST_VALIDATION_ERROR"

# Resource codes.
E_DATASET_NOT_FOUND = "DATASET_NOT_FOUND"
E_SEGMENT_NOT_FOUND = "SEGMENT_NOT_FOUND"
E_INDEX_NOT_FOUND = "INDEX_NOT_FOUND"

# Pipeline business rejections.
E_REF_INSUFFICIENT = "REF_FRAMES_INSUFFICIENT"
E_LONG_PARAMS_MISSING = "LONG_BRANCH_PARAMS_MISSING"
E_SHORT_PARAMS_MISSING = "SHORT_BRANCH_PARAMS_MISSING"

# Internal / persistence.
E_INTERNAL = "INTERNAL_ERROR"
