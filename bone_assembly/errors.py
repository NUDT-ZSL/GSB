"""Business error codes for malformed / insufficient fragment inputs.

Every error is stable and machine readable.  A fragment that raises one of
these is recorded with ``status="error"`` and never receives matching or
grouping conclusions.
"""

from __future__ import annotations


class BoneErrorCode:
    IMAGE_MISSING = "BONE_E1001_IMAGE_MISSING"
    ANNOTATION_MISSING = "BONE_E1002_ANNOTATION_MISSING"
    CONTOUR_POLYGON_MISSING = "BONE_E2001_CONTOUR_POLYGON_MISSING"
    CONTOUR_TOO_FEW_POINTS = "BONE_E2002_CONTOUR_TOO_FEW_POINTS"
    CONTOUR_DEGENERATE = "BONE_E2003_CONTOUR_DEGENERATE"
    FRACTURE_ANNOTATION_INCOMPLETE = "BONE_E3001_FRACTURE_ANNOTATION_INCOMPLETE"
    FRACTURE_EDGE_TOO_SHORT = "BONE_E3002_FRACTURE_EDGE_TOO_SHORT"

    TEXTURE_LOW_CONFIDENCE = "BONE_W5001_TEXTURE_LOW_CONFIDENCE"


ERROR_HTTP_LIKE_STAGE = {
    BoneErrorCode.IMAGE_MISSING: "image",
    BoneErrorCode.ANNOTATION_MISSING: "annotation",
    BoneErrorCode.CONTOUR_POLYGON_MISSING: "contour",
    BoneErrorCode.CONTOUR_TOO_FEW_POINTS: "contour",
    BoneErrorCode.CONTOUR_DEGENERATE: "contour",
    BoneErrorCode.FRACTURE_ANNOTATION_INCOMPLETE: "fracture",
    BoneErrorCode.FRACTURE_EDGE_TOO_SHORT: "fracture",
}


class FragmentInputError(Exception):
    """Raised when a fragment cannot be represented due to bad input."""

    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "stage": ERROR_HTTP_LIKE_STAGE.get(self.code, "unknown"),
            "details": self.details,
        }


# Geometric validation violation codes (recorded on negative pairs).
class GeomViolation:
    NORMAL_ANGLE_MISMATCH = "GEOM_NORMAL_ANGLE_MISMATCH"
    CURVATURE_TREND_MISMATCH = "GEOM_CURVATURE_TREND_MISMATCH"
    DIRECTION_DISCONTINUITY = "GEOM_DIRECTION_DISCONTINUITY"
    ALIGNMENT_OVERLAP_LOW = "GEOM_ALIGNMENT_OVERLAP_LOW"


# Review reason codes.
class ReviewReason:
    INSUFFICIENT_EVIDENCE = "REVIEW_INSUFFICIENT_EVIDENCE"
    TEMPLATE_AMBIGUOUS = "REVIEW_TEMPLATE_AMBIGUOUS"
    GROUP_CONFLICT = "REVIEW_GROUP_CONFLICT"
    CROSS_PART_CONFLICT = "REVIEW_CROSS_PART_CONFLICT"
