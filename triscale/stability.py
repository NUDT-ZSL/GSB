"""Deterministic numerical-stability assessment from scaling trajectories."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def _trajectory_digest(scaling: dict[str, Any]) -> str:
    canonical = {
        "initial_scale": scaling["initial_scale"],
        "final_scale": scaling["final_scale"],
        "events": scaling["events"],
        "steps": scaling["steps"],
        "exception_counts": scaling["exception_counts"],
    }
    payload = json.dumps(
        canonical, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def assess_stability(
    task_id: str, kernel_result: dict[str, Any]
) -> dict[str, Any]:
    """Classify a task from actual solve exceptions and scale adjustments."""

    scaling = kernel_result["scaling"]
    steps = scaling["steps"]
    events = scaling["events"]
    overflow_steps = [
        step for step in steps if bool(step["overflow"])
    ]
    underflow_steps = [
        step for step in steps if bool(step["underflow"])
    ]
    overflow_risk = bool(overflow_steps)
    underflow_risk = bool(underflow_steps)

    if overflow_risk and underflow_risk:
        level = "unstable_both"
    elif overflow_risk:
        level = "overflow_risk"
    elif underflow_risk:
        level = "underflow_risk"
    else:
        level = "stable"

    evidence: list[dict[str, Any]] = []
    for step in steps:
        if not step["overflow"] and not step["underflow"]:
            continue
        kinds: list[str] = []
        if step["overflow"]:
            kinds.append("overflow")
        if step["underflow"]:
            kinds.append("underflow")
        adjustment = step.get("adjustment")
        evidence.append(
            {
                "step": int(step["step"]),
                "phase": step["phase"],
                "kinds": kinds,
                "overflow_count": int(step["overflow_count"]),
                "underflow_count": int(step["underflow_count"]),
                "scale_before": float(step["scale_before"]),
                "scale_after": float(step["scale_after"]),
                "adjustment_trigger": (
                    adjustment["trigger"] if adjustment else None
                ),
                "max_abs_scaled_rhs": step["max_abs_scaled_rhs"],
                "max_abs_scaled_solution": step[
                    "max_abs_scaled_solution"
                ],
            }
        )

    adjustment_triggers = [event["trigger"] for event in events]
    if level == "stable":
        rationale = "所有求解尝试均未触发溢出或下溢，缩放轨迹未出现风险调整。"
    elif level == "overflow_risk":
        rationale = (
            f"{len(overflow_steps)} 个求解尝试触发溢出，"
            f"缩放调整序列为 {adjustment_triggers}。"
        )
    elif level == "underflow_risk":
        rationale = (
            f"{len(underflow_steps)} 个求解尝试触发下溢，"
            f"缩放调整序列为 {adjustment_triggers}。"
        )
    else:
        rationale = (
            f"{len(overflow_steps)} 个尝试溢出、{len(underflow_steps)} 个尝试下溢，"
            f"缩放调整序列为 {adjustment_triggers}。"
        )

    counts = scaling["exception_counts"]
    return {
        "task_id": task_id,
        "level": level,
        "overflow_risk": overflow_risk,
        "underflow_risk": underflow_risk,
        "overflow_attempts": len(overflow_steps),
        "underflow_attempts": len(underflow_steps),
        "overflow_value_count": int(counts["overflow_values"]),
        "underflow_value_count": int(counts["underflow_values"]),
        "adjustment_count": len(events),
        "adjustment_triggers": adjustment_triggers,
        "selected_scale": scaling.get("selected_scale"),
        "final_scale": float(scaling["final_scale"]),
        "evidence": evidence,
        "trajectory_digest": _trajectory_digest(scaling),
        "rule_version": "stability-rules-v1",
        "rationale": rationale,
    }
