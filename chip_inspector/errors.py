"""Business error types used to reject an unusable sample explicitly."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BusinessError(Exception):
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


E_INPUT_INVALID = "E_INPUT_INVALID"
E_MARKER_DETECTION_FAILED = "E_MARKER_DETECTION_FAILED"
E_VIGNETTING_ESTIMATE_FAILED = "E_VIGNETTING_ESTIMATE_FAILED"
E_DECONV_ESTIMATE_FAILED = "E_DECONV_ESTIMATE_FAILED"
E_DECONV_PARAMS_OUT_OF_RANGE = "E_DECONV_PARAMS_OUT_OF_RANGE"
E_DECONV_EDGE_CONFLICT = "E_DECONV_EDGE_CONFLICT"
E_GEOMETRY_FIT_FAILED = "E_GEOMETRY_FIT_FAILED"
E_CONTOUR_MEASUREMENT_FAILED = "E_CONTOUR_MEASUREMENT_FAILED"
E_OUTPUT_WRITE_FAILED = "E_OUTPUT_WRITE_FAILED"

