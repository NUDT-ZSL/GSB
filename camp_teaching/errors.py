from __future__ import annotations

from dataclasses import dataclass


class BusinessCode:
    INPUT_READ_ERROR = 1001
    PROJECT_SCHEMA_INVALID = 1002
    DUPLICATE_ID = 1003
    ACTION_TIME_INVALID = 1004
    STEP_TIMELINE_INVALID = 1005
    CAMERA_INVALID = 1006
    THRESHOLD_INVALID = 1007
    MESH_EMPTY = 1008
    MESH_INVALID = 1009
    BOUNDS_INVALID = 1010
    TERRAIN_INVALID = 1011
    STEP_ACTION_INVALID = 1012
    EQUIPMENT_REF_INVALID = 1013
    POSE_INVALID = 1014
    FRAME_SCHEDULE_INVALID = 1015
    REVISION_INVALID = 1016
    RESULT_CACHE_INVALID = 1017


@dataclass(frozen=True)
class Diagnostic:
    code: int
    message: str
    path: str

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "path": self.path}


class ValidationFailure(Exception):
    def __init__(self, errors: list[Diagnostic]):
        super().__init__(errors[0].message if errors else "project validation failed")
        self.errors = errors

    def to_dict(self) -> dict:
        return {
            "ok": False,
            "valid": False,
            "computed": False,
            "errors": [error.to_dict() for error in self.errors],
        }


def diagnostic(code: int, message: str, path: str) -> Diagnostic:
    return Diagnostic(code=code, message=message, path=path)
