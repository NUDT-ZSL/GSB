"""Structured error codes for every validated input condition.

The pipeline never silently "fixes" malformed delivery data: any structural or
semantic input problem raises :class:`RigCheckError` carrying a stable code that
the CLI prints and the acceptance suite asserts on.
"""

from __future__ import annotations

from typing import Any


class RigCheckError(Exception):
    """Base class for all domain errors with a stable machine-readable code."""

    code = "E_RIGCHECK"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"[{self.code}] {self.message}"


class InputFormatError(RigCheckError):
    code = "E_INPUT_FORMAT"


class UnitError(RigCheckError):
    code = "E_UNIT_UNSUPPORTED"


class JointNameError(RigCheckError):
    code = "E_JOINT_NAME_UNKNOWN"


class SkeletonStructureError(RigCheckError):
    code = "E_SKELETON_STRUCTURE"


class LimitsError(RigCheckError):
    code = "E_LIMITS_INVALID"


class MarkerMapError(RigCheckError):
    code = "E_MARKER_MAP"


class MarkerJointMissingError(RigCheckError):
    code = "E_MARKER_JOINT_MISSING"


class CorrespondenceError(RigCheckError):
    code = "E_CORRESPONDENCE_INCOMPLETE"


class MarkerFrameError(RigCheckError):
    code = "E_MARKER_FRAME"


class WeightSumError(RigCheckError):
    code = "E_WEIGHT_SUM"


class WeightBoneUnknownError(RigCheckError):
    code = "E_WEIGHT_BONE_UNKNOWN"


class WeightStructureError(RigCheckError):
    code = "E_WEIGHT_STRUCTURE"


class MeshStructureError(RigCheckError):
    code = "E_MESH_STRUCTURE"


class TruthDataError(RigCheckError):
    code = "E_TRUTH_DATA"


class SegmentNotFoundError(RigCheckError):
    code = "E_SEGMENT_NOT_FOUND"


class ConfigError(RigCheckError):
    code = "E_CONFIG"


class OutputError(RigCheckError):
    code = "E_OUTPUT"


# Stable catalogue used by documentation and the CLI help.
ERROR_CATALOG: dict[str, str] = {
    "E_INPUT_FORMAT": "JSON/CSV file missing, unreadable or has wrong columns.",
    "E_UNIT_UNSUPPORTED": "Declared unit/coordinate convention cannot be normalized.",
    "E_JOINT_NAME_UNKNOWN": "Joint name has no canonical id or symmetric alias.",
    "E_SKELETON_STRUCTURE": "Skeleton hierarchy has bad parent/cycle/offset data.",
    "E_LIMITS_INVALID": "Joint limit ranges are malformed or inverted.",
    "E_MARKER_MAP": "Marker map is duplicated or has bad role/offset fields.",
    "E_MARKER_JOINT_MISSING": "A marker maps to a joint absent from the skeleton.",
    "E_CORRESPONDENCE_INCOMPLETE": "Tracked joints lack a complete marker cluster (or vice versa).",
    "E_MARKER_FRAME": "Marker trajectory frames/time steps are inconsistent.",
    "E_WEIGHT_SUM": "A vertex weight row does not sum to 1 within tolerance.",
    "E_WEIGHT_BONE_UNKNOWN": "A weight row references a bone not in the skeleton.",
    "E_WEIGHT_STRUCTURE": "Weights are missing, duplicated or bind more than 4 bones.",
    "E_MESH_STRUCTURE": "Mesh vertices/faces/edges are incomplete or reference missing ids.",
    "E_TRUTH_DATA": "Truth angles/reference vertices do not match frames or joints.",
    "E_SEGMENT_NOT_FOUND": "Requested segment id is absent from the dataset.",
    "E_CONFIG": "Pipeline configuration is invalid.",
    "E_OUTPUT": "An output artifact could not be written.",
}
