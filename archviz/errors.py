"""Stable business errors used by every component."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class ArchvizError(Exception):
    code: str
    field: str
    message: str
    value: Any | None = None

    def __str__(self) -> str:
        return f"{self.code} at {self.field}: {self.message}"

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "field": self.field,
            "message": self.message,
        }
        if self.value is not None:
            result["value"] = self.value
        return result


E_SCENE_IO = "E_SCENE_IO"
E_SCENE_JSON = "E_SCENE_JSON"
E_SCENE_FORMAT = "E_SCENE_FORMAT"
E_MATERIAL_DIFFUSE_RANGE = "E_MATERIAL_DIFFUSE_RANGE"
E_MATERIAL_VALUE_RANGE = "E_MATERIAL_VALUE_RANGE"
E_LIGHT_INTENSITY_NEGATIVE = "E_LIGHT_INTENSITY_NEGATIVE"
E_LIGHT_VALUE_INVALID = "E_LIGHT_VALUE_INVALID"
E_PROBE_SPACING_INVALID = "E_PROBE_SPACING_INVALID"
E_CAMERA_SEQUENCE_EMPTY = "E_CAMERA_SEQUENCE_EMPTY"
E_CAMERA_VALUE_INVALID = "E_CAMERA_VALUE_INVALID"
E_MESH_ARRAY_INVALID = "E_MESH_ARRAY_INVALID"
E_EDIT_FORMAT = "E_EDIT_FORMAT"
E_EDIT_MATERIAL_NOT_FOUND = "E_EDIT_MATERIAL_NOT_FOUND"
E_EDIT_LIGHT_NOT_FOUND = "E_EDIT_LIGHT_NOT_FOUND"
E_EDIT_MATERIAL_DIFFUSE_RANGE = "E_EDIT_MATERIAL_DIFFUSE_RANGE"
E_EDIT_LIGHT_INTENSITY_NEGATIVE = "E_EDIT_LIGHT_INTENSITY_NEGATIVE"
E_REFERENCE_MISSING = "E_REFERENCE_MISSING"
E_REFERENCE_INVALID = "E_REFERENCE_INVALID"
E_OUTPUT_IO = "E_OUTPUT_IO"


def fail(code: str, field: str, message: str, value: Any | None = None) -> None:
    raise ArchvizError(code=code, field=field, message=message, value=value)


def parse_error_payload(exc: Exception) -> dict[str, str]:
    if isinstance(exc, ArchvizError):
        return exc.as_dict()
    return {
        "code": "E_INTERNAL",
        "field": "$",
        "message": str(exc) or exc.__class__.__name__,
    }
