"""Public planning entrypoints."""

from __future__ import annotations

from typing import Any

from .engine import compute_plan
from .health import build_health
from .model import normalize_project
from .validation import require_valid


def plan_project(
    project: dict[str, Any],
    *,
    recompute_flow_ids: set[str] | None = None,
    baseline_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    require_valid(project)
    normalized = normalize_project(project)
    return compute_plan(
        normalized,
        recompute_flow_ids=recompute_flow_ids,
        baseline_plan=baseline_plan,
    )


def compute_path_health(project: dict[str, Any]) -> dict[str, Any]:
    require_valid(project)
    normalized = normalize_project(project)
    return build_health(normalized)


def validate_or_raise(project: dict[str, Any]) -> dict[str, Any]:
    return require_valid(project)
