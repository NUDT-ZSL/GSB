"""Planar shadow-puppet arm solver and lamp-screen contour checker."""

from .schema import SchemaValidationError, Scene, load_scene, validate_scene
from .kinematics import FKResult, forward_kinematics, project_points
from .solver import TargetSolution, solve_scene_targets, solve_target
from .storage import VersionError, VersionStore

__all__ = [
    "FKResult",
    "Scene",
    "SchemaValidationError",
    "TargetSolution",
    "VersionError",
    "VersionStore",
    "forward_kinematics",
    "load_scene",
    "project_points",
    "solve_scene_targets",
    "solve_target",
    "validate_scene",
]
