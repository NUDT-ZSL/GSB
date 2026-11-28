"""Grid metering communication path-planning toolkit."""

from __future__ import annotations

from .errors import ProjectValidationError
from .fixtures import build_acceptance_project
from .generator import generate_project
from .incremental import compare_plans, incremental_replan
from .patch import apply_project_patch
from .planner import compute_path_health, plan_project, validate_or_raise
from .validation import require_valid, validate_project

__all__ = [
    "ProjectValidationError",
    "apply_project_patch",
    "build_acceptance_project",
    "compare_plans",
    "compute_path_health",
    "generate_project",
    "incremental_replan",
    "plan_project",
    "require_valid",
    "validate_or_raise",
    "validate_project",
]

__version__ = "1.0.0"
