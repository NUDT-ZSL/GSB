#!/usr/bin/env python3
"""Executable entrypoint for the grid metering communication planner."""

from __future__ import annotations

from grid_comm_planner import (
    ProjectValidationError,
    apply_project_patch,
    build_acceptance_project,
    compare_plans,
    compute_path_health,
    generate_project,
    incremental_replan,
    plan_project,
    require_valid,
    validate_or_raise,
    validate_project,
)
from grid_comm_planner.cli import main

__all__ = [
    "ProjectValidationError",
    "apply_project_patch",
    "build_acceptance_project",
    "compare_plans",
    "compute_path_health",
    "generate_project",
    "incremental_replan",
    "main",
    "plan_project",
    "require_valid",
    "validate_or_raise",
    "validate_project",
]


if __name__ == "__main__":
    raise SystemExit(main())
