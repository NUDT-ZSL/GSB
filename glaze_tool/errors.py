"""Business errors shared by the CLI and the library API."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class BusinessError(Exception):
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "details": self.details,
            },
        }


E_FORMULA_EMPTY = "E_FORMULA_EMPTY"
E_FORMULA_NONPOSITIVE = "E_FORMULA_NONPOSITIVE"
E_FORMULA_NONFINITE = "E_FORMULA_NONFINITE"
E_FORMULA_DUPLICATE_OXIDE = "E_FORMULA_DUPLICATE_OXIDE"
E_CURVE_TOO_FEW_POINTS = "E_CURVE_TOO_FEW_POINTS"
E_CURVE_TIME_NOT_MONOTONIC = "E_CURVE_TIME_NOT_MONOTONIC"
E_CURVE_NONFINITE = "E_CURVE_NONFINITE"
E_CURVE_INVALID_SAMPLES = "E_CURVE_INVALID_SAMPLES"
E_MESH_EMPTY = "E_MESH_EMPTY"
E_MESH_INVALID_INDEX = "E_MESH_INVALID_INDEX"
E_MESH_DEGENERATE_FACE = "E_MESH_DEGENERATE_FACE"
E_SHAPE_PARAM_LENGTH = "E_SHAPE_PARAM_LENGTH"
E_SHAPE_PARAM_NONFINITE = "E_SHAPE_PARAM_NONFINITE"
E_SEED_INVALID = "E_SEED_INVALID"
E_STEPS_INVALID = "E_STEPS_INVALID"
E_NO_CONDITION_CHANGE = "E_NO_CONDITION_CHANGE"
E_INCOMPATIBLE_CURVE = "E_INCOMPATIBLE_CURVE"
E_INCOMPATIBLE_FORMULA = "E_INCOMPATIBLE_FORMULA"
E_SNAPSHOT_NOT_FOUND = "E_SNAPSHOT_NOT_FOUND"
E_SNAPSHOT_CORRUPT = "E_SNAPSHOT_CORRUPT"
E_INPUT_FILE = "E_INPUT_FILE"
E_OUTPUT_FILE = "E_OUTPUT_FILE"
E_INTERNAL = "E_INTERNAL"

