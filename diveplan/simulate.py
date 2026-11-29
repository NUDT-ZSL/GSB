"""Route sampling, optical synthesis, action judgement, and cause attribution."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Any

from .errors import fail
from .fields import (
    attenuation_for,
    clear_depth_reference,
    interpolate_route_position,
    raw_visible_range,
    sample_times_for_segment,
    terrain_depth_at,
    turbidity_sample,
)
from .util import clamp, deep_copy, horizontal_angle_deg
from .validate import validate_project


CAUSE_ORDER = ["turbidity", "depth", "heading"]
CAUSE_LABELS = {
    "turbidity": "浑浊不足",
    "depth": "深度超限",
    "heading": "朝向背向",
    "reference_distance": "参照距离超限",
}


def _actions_by_segment(project: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for action in project["actions"]:
        grouped[str(action["segment_id"])].append(action)
    return grouped


def segment_samples(
    project: dict[str, Any],
    segment: dict[str, Any],
    actions: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Sample one route segment at fixed intervals plus action timestamps."""
    if actions is None:
        actions = _actions_by_segment(project).get(str(segment["id"]), [])
    times = sample_times_for_segment(project, segment, actions)
    samples: list[dict[str, Any]] = []
    for t_s in times:
        x_m, y_m, planned_depth = interpolate_route_position(segment, t_s)
        seabed = terrain_depth_at(project["terrain"], x_m, y_m)
        optical = turbidity_sample(project, x_m, y_m, planned_depth, t_s)
        samples.append(
            {
                "t_s": float(t_s),
                "x_m": x_m,
                "y_m": y_m,
                "planned_depth_m": planned_depth,
                "terrain_depth_m": seabed,
                "clearance_to_seabed_m": seabed - planned_depth,
                "concentration_ntu": optical["concentration_ntu"],
                "attenuation_per_m": optical["attenuation_per_m"],
                "visual_distance_m": optical["visual_distance_m"],
                "turbidity_grade": optical["turbidity_grade"],
                "visibility_band": optical["visibility_band"],
                "zones_active": optical["zones_active"],
                "events_active": optical["events_active"],
                "zone_contributions_ntu": optical["zone_contributions_ntu"],
            }
        )
    return samples


def segment_curve(samples: list[dict[str, Any]]) -> dict[str, Any]:
    if not samples:
        return {
            "min_visual_distance_m": 0.0,
            "max_visual_distance_m": 0.0,
            "mean_visual_distance_m": 0.0,
            "min_concentration_ntu": 0.0,
            "max_concentration_ntu": 0.0,
            "grades": [],
            "visibility_bands": [],
            "grade_runs": [],
            "visibility_runs": [],
            "event_boundaries": [],
        }
    distances = [float(item["visual_distance_m"]) for item in samples]
    concentrations = [float(item["concentration_ntu"]) for item in samples]
    grades = sorted({str(item["turbidity_grade"]) for item in samples})
    bands = sorted({str(item["visibility_band"]) for item in samples})
    event_boundaries = sorted(
        {
            (str(item["t_s"]), str(event_id))
            for item in samples
            for event_id in item["events_active"]
        },
        key=lambda pair: (float(pair[0]), pair[1]),
    )
    grade_runs = _contiguous_runs(samples, "turbidity_grade")
    visibility_runs = _contiguous_runs(samples, "visibility_band")
    return {
        "min_visual_distance_m": min(distances),
        "max_visual_distance_m": max(distances),
        "mean_visual_distance_m": sum(distances) / len(distances),
        "min_concentration_ntu": min(concentrations),
        "max_concentration_ntu": max(concentrations),
        "grades": grades,
        "visibility_bands": bands,
        "grade_runs": grade_runs,
        "visibility_runs": visibility_runs,
        "event_boundaries": [
            {"t_s": float(t), "event_id": event_id}
            for t, event_id in event_boundaries
        ],
    }


def _contiguous_runs(samples: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for sample in samples:
        value = str(sample[field])
        if current is None or current["value"] != value:
            if current is not None:
                current["end_t_s"] = float(previous["t_s"])
                runs.append(current)
            current = {
                "value": value,
                "start_t_s": float(sample["t_s"]),
                "end_t_s": float(sample["t_s"]),
                "sample_count": 1,
                "min_visual_distance_m": float(sample["visual_distance_m"]),
                "max_visual_distance_m": float(sample["visual_distance_m"]),
            }
        else:
            current["end_t_s"] = float(sample["t_s"])
            current["sample_count"] += 1
            current["min_visual_distance_m"] = min(
                current["min_visual_distance_m"], float(sample["visual_distance_m"])
            )
            current["max_visual_distance_m"] = max(
                current["max_visual_distance_m"], float(sample["visual_distance_m"])
            )
        previous = sample
    if current is not None:
        runs.append(current)
    return runs


def _cause_shares(
    project: dict[str, Any],
    action: dict[str, Any],
    sample: dict[str, Any],
    angle_deg: float,
    reference_distance_m: float,
) -> dict[str, Any]:
    depth = float(sample["planned_depth_m"])
    concentration = float(sample["concentration_ntu"])
    water = project["water"]
    raw_actual = raw_visible_range(concentration, depth, water)
    clear = clear_depth_reference(depth, water)
    orientation_factor = max(0.0, math.cos(math.radians(angle_deg)))

    turbidity_loss = max(0.0, clear["depth_clear_m"] - raw_actual)
    depth_loss = max(0.0, clear["surface_clear_m"] - clear["depth_clear_m"])
    heading_loss = max(0.0, raw_actual * (1.0 - orientation_factor))
    reach_deficit = max(0.0, reference_distance_m - raw_actual)
    losses = {
        "turbidity": turbidity_loss,
        "depth": depth_loss,
        "heading": heading_loss,
    }
    total = sum(losses.values())
    if total <= 1e-12:
        shares = {key: 0.0 for key in losses}
    else:
        shares = {key: value / total for key, value in losses.items()}
    return {
        "losses_m": losses,
        "shares": shares,
        "orientation_factor": orientation_factor,
        "raw_actual_m": raw_actual,
        "clear_depth_m": clear["depth_clear_m"],
        "clear_surface_m": clear["surface_clear_m"],
        "reference_reach_deficit_m": reach_deficit,
    }


def classify_failure_cause(
    project: dict[str, Any],
    action: dict[str, Any],
    sample: dict[str, Any],
    angle_deg: float,
    reference_distance_m: float,
) -> dict[str, Any]:
    rules = project["cause_rules"]
    metrics = _cause_shares(project, action, sample, angle_deg, reference_distance_m)
    concentration = float(sample["concentration_ntu"])
    depth = float(sample["planned_depth_m"])
    thresholds = {
        "turbidity_min_ntu": float(rules["turbidity_min_ntu"]),
        "depth_min_m": float(rules["depth_min_m"]),
        "heading_min_deg": float(rules["heading_min_deg"]),
    }
    flags = {
        "turbidity": concentration >= thresholds["turbidity_min_ntu"],
        "depth": depth >= thresholds["depth_min_m"],
        "heading": angle_deg >= thresholds["heading_min_deg"],
    }
    triggered = [cause for cause in CAUSE_ORDER if flags[cause]]
    shares = metrics["shares"]

    if len(triggered) == 3:
        main: str | None = "turbidity"
        secondary = ["depth", "heading"]
        basis = "三类成因边界同时满足，按 浑浊不足 > 深度超限 > 朝向背向 定序"
    elif triggered:
        main = max(
            triggered,
            key=lambda cause: (shares[cause], -CAUSE_ORDER.index(cause)),
        )
        secondary = [cause for cause in triggered if cause != main]
        basis = "存在边界命中，主因取命中成因中的最大损失份额"
    else:
        candidates = [
            cause for cause in CAUSE_ORDER if shares[cause] > 0.0 or flags[cause]
        ]
        if candidates:
            main = max(
                candidates,
                key=lambda cause: (
                    shares[cause],
                    -CAUSE_ORDER.index(cause) if cause in CAUSE_ORDER else -99,
                ),
            )
            basis = "无边界命中，主因取物理损失份额最大者"
        else:
            main = "reference_distance"
            basis = "无边界命中且光学损失为零，按参照距离超限兜底"
        secondary = []

    share_min = float(rules["secondary_share_min"])
    for cause in CAUSE_ORDER:
        if cause == main or cause in secondary:
            continue
        if flags[cause] or shares[cause] >= share_min:
            secondary.append(cause)
    secondary = [cause for cause in CAUSE_ORDER if cause in secondary]

    return {
        "main": main,
        "main_label": CAUSE_LABELS[main],
        "secondary": secondary,
        "secondary_labels": [CAUSE_LABELS[cause] for cause in secondary],
        "all": [main] + secondary,
        "labels": {
            cause: CAUSE_LABELS[cause]
            for cause in [main] + secondary
        },
        "boundary_flags": flags,
        "thresholds": thresholds,
        "observed": {
            "concentration_ntu": concentration,
            "depth_m": depth,
            "heading_angle_deg": angle_deg,
        },
        "losses_m": metrics["losses_m"],
        "shares": metrics["shares"],
        "orientation_factor": metrics["orientation_factor"],
        "raw_actual_m": metrics["raw_actual_m"],
        "clear_depth_m": metrics["clear_depth_m"],
        "clear_surface_m": metrics["clear_surface_m"],
        "reference_reach_deficit_m": metrics["reference_reach_deficit_m"],
        "basis": basis,
    }


def evaluate_action(project: dict[str, Any], action: dict[str, Any]) -> dict[str, Any]:
    segment = next(
        item
        for item in project["route"]["segments"]
        if str(item["id"]) == str(action["segment_id"])
    )
    t_s = float(action["t_s"])
    x_m, y_m, depth_m = interpolate_route_position(segment, t_s)
    optical = turbidity_sample(project, x_m, y_m, depth_m, t_s)
    reference = action["reference"]
    dx = float(reference["x_m"]) - x_m
    dy = float(reference["y_m"]) - y_m
    dz = float(reference["depth_m"]) - depth_m
    reference_distance = math.sqrt(dx * dx + dy * dy + dz * dz)
    bearing, angle = horizontal_angle_deg(float(action["heading_deg"]), dx, dy)
    orientation_factor = max(0.0, math.cos(math.radians(angle)))
    visual = float(optical["visual_distance_m"])
    minimum = float(action["min_visibility_m"])
    max_angle = float(action["max_reference_angle_deg"])

    environment_ok = visual >= minimum
    reference_in_range = reference_distance <= visual
    heading_in_fov = angle <= max_angle
    reference_visible = reference_in_range and heading_in_fov
    passed = environment_ok and reference_visible

    basis: list[str] = []
    basis.append(
        f"可视距离 {visual:.3f}m {'>=' if environment_ok else '<'} 最低能见度 {minimum:.3f}m"
    )
    basis.append(
        f"参照距离 {reference_distance:.3f}m {'<=' if reference_in_range else '>'} 可视距离 {visual:.3f}m"
    )
    basis.append(
        f"朝向夹角 {angle:.3f}° {'<=' if heading_in_fov else '>'} 最大参照夹角 {max_angle:.3f}°"
    )
    if passed:
        basis.append("三项均满足，判定达标")

    result = {
        "id": str(action["id"]),
        "name": action.get("name", ""),
        "segment_id": str(action["segment_id"]),
        "t_s": t_s,
        "position": {"x_m": x_m, "y_m": y_m, "depth_m": depth_m},
        "terrain_depth_m": terrain_depth_at(project["terrain"], x_m, y_m),
        "heading_deg": float(action["heading_deg"]),
        "reference": {
            "x_m": float(reference["x_m"]),
            "y_m": float(reference["y_m"]),
            "depth_m": float(reference["depth_m"]),
        },
        "reference_distance_m": reference_distance,
        "bearing_deg": bearing,
        "heading_angle_deg": angle,
        "orientation_factor": orientation_factor,
        "effective_reference_visibility_m": visual * orientation_factor,
        "visual_distance_m": visual,
        "min_visibility_m": minimum,
        "max_reference_angle_deg": max_angle,
        "environment_ok": environment_ok,
        "reference_in_range": reference_in_range,
        "heading_in_fov": heading_in_fov,
        "reference_visible": reference_visible,
        "pass": passed,
        "judgment": "PASS" if passed else "FAIL",
        "judgment_basis": basis,
        "concentration_ntu": float(optical["concentration_ntu"]),
        "attenuation_per_m": float(optical["attenuation_per_m"]),
        "turbidity_grade": str(optical["turbidity_grade"]),
        "visibility_band": str(optical["visibility_band"]),
        "zones_active": optical["zones_active"],
        "events_active": optical["events_active"],
        "zone_contributions_ntu": optical["zone_contributions_ntu"],
    }
    if not passed:
        cause_sample = {
            "planned_depth_m": depth_m,
            "concentration_ntu": float(optical["concentration_ntu"]),
        }
        result["cause"] = classify_failure_cause(
            project, action, cause_sample, angle, reference_distance
        )
    else:
        result["cause"] = None
    return result


def action_input_signature(project: dict[str, Any], action: dict[str, Any]) -> dict[str, Any]:
    """All action inputs that can alter its judgement, used by invalidation."""
    result = evaluate_action(project, action)
    return {
        "t_s": result["t_s"],
        "position": result["position"],
        "heading_deg": result["heading_deg"],
        "reference": result["reference"],
        "min_visibility_m": result["min_visibility_m"],
        "max_reference_angle_deg": result["max_reference_angle_deg"],
        "concentration_ntu": result["concentration_ntu"],
        "attenuation_per_m": result["attenuation_per_m"],
        "visual_distance_m": result["visual_distance_m"],
        "turbidity_grade": result["turbidity_grade"],
        "visibility_band": result["visibility_band"],
        "zones_active": result["zones_active"],
        "events_active": result["events_active"],
        "cause_rules": project["cause_rules"],
    }


def _monotonicity_checks(
    project: dict[str, Any],
    segments: list[dict[str, Any]],
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []

    for segment in segments:
        samples = segment["samples"]
        for index in range(1, len(samples)):
            previous = samples[index - 1]
            current = samples[index]
            if (
                float(current["planned_depth_m"]) + 1e-12
                >= float(previous["planned_depth_m"])
                and float(current["concentration_ntu"]) + 1e-12
                >= float(previous["concentration_ntu"])
            ):
                check = {
                    "kind": "route_pair",
                    "segment_id": segment["id"],
                    "t_previous_s": previous["t_s"],
                    "t_current_s": current["t_s"],
                    "previous_visual_distance_m": previous["visual_distance_m"],
                    "current_visual_distance_m": current["visual_distance_m"],
                    "non_increasing": float(current["visual_distance_m"])
                    <= float(previous["visual_distance_m"]) + 1e-9,
                }
                checks.append(check)
                if not check["non_increasing"]:
                    violations.append(check)

    water = project["water"]
    representative_depth = 16.0
    fixed_depth_distances = [
        raw_visible_range(concentration, representative_depth, water)
        for concentration in [0.0, 5.0, 10.0, 20.0, 30.0, 40.0, 60.0]
    ]
    check = {
        "kind": "fixed_depth_vs_turbidity",
        "depth_m": representative_depth,
        "distances_m": fixed_depth_distances,
        "non_increasing": all(
            later <= earlier + 1e-9
            for earlier, later in zip(fixed_depth_distances, fixed_depth_distances[1:])
        ),
    }
    checks.append(check)
    if not check["non_increasing"]:
        violations.append(check)

    representative_concentration = 20.0
    fixed_turbidity_distances = [
        raw_visible_range(representative_concentration, depth, water)
        for depth in [0.0, 5.0, 10.0, 20.0, 30.0, 40.0]
    ]
    check = {
        "kind": "fixed_turbidity_vs_depth",
        "concentration_ntu": representative_concentration,
        "distances_m": fixed_turbidity_distances,
        "non_increasing": all(
            later <= earlier + 1e-9
            for earlier, later in zip(
                fixed_turbidity_distances, fixed_turbidity_distances[1:]
            )
        ),
    }
    checks.append(check)
    if not check["non_increasing"]:
        violations.append(check)

    if violations:
        raise fail(
            "DIVE-E017",
            "可视距离单调性检查失败",
            violations=violations[:5],
        )
    return {
        "pass": True,
        "checks": checks,
        "violations": [],
    }


def _summary(actions: list[dict[str, Any]]) -> dict[str, Any]:
    failures = [action for action in actions if not action["pass"]]
    pass_count = len(actions) - len(failures)
    cause_counter: Counter[str] = Counter()
    secondary_counter: Counter[str] = Counter()
    for action in failures:
        cause = action.get("cause") or {}
        if cause.get("main"):
            cause_counter[str(cause["main"])] += 1
        for item in cause.get("secondary", []):
            secondary_counter[str(item)] += 1

    by_segment: dict[str, dict[str, Any]] = {}
    by_grade: dict[str, dict[str, Any]] = {}
    by_zone: dict[str, dict[str, Any]] = {}
    for action in actions:
        segment_id = str(action["segment_id"])
        segment_bucket = by_segment.setdefault(
            segment_id,
            {"total": 0, "fail": 0, "fail_ids": [], "causes": Counter()},
        )
        segment_bucket["total"] += 1
        if not action["pass"]:
            segment_bucket["fail"] += 1
            segment_bucket["fail_ids"].append(action["id"])
            segment_bucket["causes"][str(action["cause"]["main"])] += 1

        grade = str(action["turbidity_grade"])
        grade_bucket = by_grade.setdefault(
            grade, {"total": 0, "fail": 0, "fail_ids": []}
        )
        grade_bucket["total"] += 1
        if not action["pass"]:
            grade_bucket["fail"] += 1
            grade_bucket["fail_ids"].append(action["id"])

        zones = list(action["zones_active"]) or ["BACKGROUND"]
        for zone in zones:
            zone_bucket = by_zone.setdefault(
                zone, {"total": 0, "fail": 0, "fail_ids": [], "causes": Counter()}
            )
            zone_bucket["total"] += 1
            if not action["pass"]:
                zone_bucket["fail"] += 1
                zone_bucket["fail_ids"].append(action["id"])
                zone_bucket["causes"][str(action["cause"]["main"])] += 1

    for bucket in list(by_segment.values()) + list(by_zone.values()):
        bucket["causes"] = dict(bucket["causes"])

    return {
        "action_count": len(actions),
        "pass_count": pass_count,
        "fail_count": len(failures),
        "pass_rate": pass_count / len(actions) if actions else 0.0,
        "failure_ids": [action["id"] for action in failures],
        "cause_distribution": dict(cause_counter),
        "secondary_cause_distribution": dict(secondary_counter),
        "by_segment": by_segment,
        "by_turbidity_grade": by_grade,
        "by_turbidity_zone": by_zone,
    }


def simulate_project(
    project: dict[str, Any],
    *,
    validate: bool = True,
    reuse: dict[str, Any] | None = None,
    affected_segments: set[str] | None = None,
    affected_actions: set[str] | None = None,
) -> dict[str, Any]:
    """Run full simulation or a local recompute with reused nodes."""
    if validate:
        validate_project(project)

    grouped = _actions_by_segment(project)
    if reuse is None:
        recompute_segments = {str(segment["id"]) for segment in project["route"]["segments"]}
        recompute_actions = {str(action["id"]) for action in project["actions"]}
    else:
        recompute_segments = (
            set(affected_segments)
            if affected_segments is not None
            else {str(segment["id"]) for segment in project["route"]["segments"]}
        )
        recompute_actions = (
            set(affected_actions)
            if affected_actions is not None
            else {str(action["id"]) for action in project["actions"]}
        )

    reused_segment_ids: list[str] = []
    recomputed_segment_ids: list[str] = []
    old_segments = {
        str(item["id"]): item for item in (reuse or {}).get("segments", [])
    }
    segments: list[dict[str, Any]] = []
    for segment in project["route"]["segments"]:
        segment_id = str(segment["id"])
        if reuse is not None and segment_id not in recompute_segments and segment_id in old_segments:
            segments.append(deep_copy(old_segments[segment_id]))
            reused_segment_ids.append(segment_id)
            continue
        samples = segment_samples(project, segment, grouped.get(segment_id, []))
        segments.append(
            {
                "id": segment_id,
                "name": segment.get("name", ""),
                "start_s": float(segment["start_s"]),
                "end_s": float(segment["end_s"]),
                "samples": samples,
                "curve": segment_curve(samples),
            }
        )
        recomputed_segment_ids.append(segment_id)

    old_actions = {
        str(item["id"]): item for item in (reuse or {}).get("actions", [])
    }
    actions: list[dict[str, Any]] = []
    reused_action_ids: list[str] = []
    recomputed_action_ids: list[str] = []
    for action in project["actions"]:
        action_id = str(action["id"])
        if reuse is not None and action_id not in recompute_actions and action_id in old_actions:
            actions.append(deep_copy(old_actions[action_id]))
            reused_action_ids.append(action_id)
            continue
        actions.append(evaluate_action(project, action))
        recomputed_action_ids.append(action_id)

    monotonicity = _monotonicity_checks(project, segments)
    summary = _summary(actions)
    return {
        "schema_version": "1.0",
        "document": "dive.simulation",
        "project_id": project["project_id"],
        "seed": project["seed"],
        "event_semantics": "start_inclusive_end_exclusive",
        "segments": segments,
        "actions": actions,
        "monotonicity": monotonicity,
        "summary": summary,
        "recompute": {
            "mode": "local" if reuse is not None else "full",
            "reused_segments": reused_segment_ids,
            "recomputed_segments": recomputed_segment_ids,
            "reused_actions": reused_action_ids,
            "recomputed_actions": recomputed_action_ids,
        },
    }
