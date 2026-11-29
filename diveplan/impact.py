"""Revision invalidation closure, independent verification, and local recompute."""

from __future__ import annotations

from typing import Any

from .errors import BusinessError, fail
from .revision import apply_revision
from .simulate import (
    action_input_signature,
    segment_samples,
    simulate_project,
)
from .util import deep_copy, is_number
from .validate import validate_project, validate_revision_entries


TOL = 1e-9


def _numeric_equal(left: Any, right: Any, tolerance: float = TOL) -> bool:
    if is_number(left) and is_number(right):
        return abs(float(left) - float(right)) <= tolerance
    return left == right


def _diff_values(left: Any, right: Any, prefix: str = "") -> list[str]:
    paths: list[str] = []
    if is_number(left) and is_number(right):
        if not _numeric_equal(left, right):
            paths.append(prefix or "value")
        return paths
    if isinstance(left, dict) and isinstance(right, dict):
        for key in sorted(set(left) | set(right)):
            if key not in left or key not in right:
                paths.append(f"{prefix}.{key}" if prefix else str(key))
            else:
                paths.extend(_diff_values(left[key], right[key], f"{prefix}.{key}" if prefix else str(key)))
        return paths
    if isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            paths.append(f"{prefix}.length" if prefix else "length")
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            paths.extend(
                _diff_values(
                    left_item,
                    right_item,
                    f"{prefix}[{index}]" if prefix else f"[{index}]",
                )
            )
        return paths
    if left != right:
        paths.append(prefix or "value")
    return paths


def _field_reasons(paths: list[str]) -> list[str]:
    reasons: set[str] = set()
    for path in paths:
        field = path.split(".")[-1].split("[")[0]
        if path.startswith("reference.") or path.startswith("reference"):
            reasons.add("action_parameter")
            continue
        if path.startswith("position"):
            reasons.add("route_geometry")
            continue
        if field in {
            "t_s",
            "x_m",
            "y_m",
            "planned_depth_m",
            "terrain_depth_m",
            "clearance_to_seabed_m",
            "length",
        }:
            reasons.add("route_geometry")
        elif field in {"concentration_ntu", "zone_contributions_ntu", "zones_active"}:
            reasons.add("turbidity")
        elif field == "events_active":
            reasons.add("event")
        elif field in {
            "attenuation_per_m",
            "visual_distance_m",
            "turbidity_grade",
            "visibility_band",
        }:
            reasons.add("optics")
        elif field in {
            "heading_deg",
            "reference",
            "min_visibility_m",
            "max_reference_angle_deg",
            "reference_distance_m",
            "cause_rules",
        }:
            reasons.add("action_parameter")
        elif field in {"position", "depth_m"}:
            reasons.add("route_geometry")
    order = [
        "route_geometry",
        "turbidity",
        "event",
        "optics",
        "action_parameter",
    ]
    return [reason for reason in order if reason in reasons] or ["optics"]


def _segment_changes(
    previous: dict[str, Any],
    current: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    previous_segments = {
        str(item["id"]): item for item in previous["route"]["segments"]
    }
    current_segments = {
        str(item["id"]): item for item in current["route"]["segments"]
    }
    changed: dict[str, dict[str, Any]] = {}
    for segment_id in sorted(previous_segments):
        old_segment = previous_segments[segment_id]
        new_segment = current_segments[segment_id]
        old_samples = segment_samples(previous, old_segment)
        new_samples = segment_samples(current, new_segment)
        paths = _diff_values(old_samples, new_samples)
        if not paths:
            continue
        changed_indices: list[int] = []
        for index in range(min(len(old_samples), len(new_samples))):
            if _diff_values(old_samples[index], new_samples[index]):
                changed_indices.append(index)
        first_index = changed_indices[0] if changed_indices else 0
        first_sample = (
            new_samples[first_index]
            if first_index < len(new_samples)
            else old_samples[first_index]
        )
        zones: set[str] = set()
        for index in changed_indices:
            if index < len(old_samples):
                zones.update(str(zone) for zone in old_samples[index]["zones_active"])
            if index < len(new_samples):
                zones.update(str(zone) for zone in new_samples[index]["zones_active"])
        changed[segment_id] = {
            "id": segment_id,
            "reasons": _field_reasons(paths),
            "changed_sample_count": max(len(changed_indices), abs(len(new_samples) - len(old_samples))),
            "first_changed_t_s": float(first_sample["t_s"]),
            "zone_ids": sorted(zones) if zones else ["BACKGROUND"],
            "left_sample_count": len(old_samples),
            "right_sample_count": len(new_samples),
            "diff_paths": paths[:12],
        }
    return changed


def _action_changes(
    previous: dict[str, Any],
    current: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    previous_actions = {
        str(item["id"]): item for item in previous["actions"]
    }
    current_actions = {
        str(item["id"]): item for item in current["actions"]
    }
    changed: dict[str, dict[str, Any]] = {}
    for action_id in sorted(previous_actions):
        old_signature = action_input_signature(previous, previous_actions[action_id])
        new_signature = action_input_signature(current, current_actions[action_id])
        paths = _diff_values(old_signature, new_signature)
        if not paths:
            continue
        changed[action_id] = {
            "id": action_id,
            "segment_id": str(current_actions[action_id]["segment_id"]),
            "reasons": _field_reasons(paths),
            "first_changed_field": paths[0],
            "diff_paths": paths[:12],
            "zone_ids": sorted(
                set(str(zone) for zone in new_signature.get("zones_active", []))
                or set(str(zone) for zone in old_signature.get("zones_active", []))
            )
            or ["BACKGROUND"],
        }
    return changed


def _revision_scope(
    previous: dict[str, Any],
    current: dict[str, Any],
    revision: dict[str, Any],
) -> dict[str, Any]:
    segment_changes = _segment_changes(previous, current)
    action_changes = _action_changes(previous, current)
    revision_type = str(revision["type"])
    target_id = str(revision["target_id"])

    if revision_type in {"action_threshold", "action_reference"} and target_id in action_changes:
        action_changes[target_id]["direct"] = True
        if "action_parameter" not in action_changes[target_id]["reasons"]:
            action_changes[target_id]["reasons"].append("action_parameter")

    affected_zones: set[str] = set()
    if revision_type == "turbidity_param" and target_id != "WATER":
        affected_zones.add(target_id)
    if revision_type == "turbidity_event":
        for event in previous["events"]:
            if str(event["id"]) == target_id:
                affected_zones.add(str(event["zone_id"]))

    for record in segment_changes.values():
        affected_zones.update(record["zone_ids"])
    for record in action_changes.values():
        affected_zones.update(record["zone_ids"])

    affected_action_ids = set(action_changes)
    mapping = []
    for segment_id, record in segment_changes.items():
        action_ids = [
            action_id
            for action_id, action_record in action_changes.items()
            if action_record["segment_id"] == segment_id
        ]
        mapping.append(
            {
                "segment_id": segment_id,
                "zone_ids": record["zone_ids"],
                "action_ids": sorted(action_ids),
                "reasons": record["reasons"],
            }
        )

    closure = []
    for segment_id in segment_changes:
        actions_in_segment = [
            str(action["id"])
            for action in current["actions"]
            if str(action["segment_id"]) == segment_id
        ]
        closure.append(
            {
                "segment_id": segment_id,
                "actions_in_segment": actions_in_segment,
                "invalidated_actions": [
                    action_id for action_id in actions_in_segment if action_id in affected_action_ids
                ],
            }
        )

    return {
        "id": str(revision["id"]),
        "type": revision_type,
        "target_id": target_id,
        "path": str(revision["path"]),
        "value": deep_copy(revision["value"]),
        "note": revision.get("note", ""),
        "affected_segments": list(segment_changes.values()),
        "affected_actions": list(action_changes.values()),
        "affected_zone_ids": sorted(affected_zones),
        "affected_sample_count": sum(
            record["changed_sample_count"] for record in segment_changes.values()
        ),
        "turbidity_segment_mapping": mapping,
        "dependency_closure": closure,
    }


def _compare_simulations(
    local: dict[str, Any],
    full: dict[str, Any],
    scope: dict[str, Any],
) -> dict[str, Any]:
    full_actions = {str(item["id"]): item for item in full["actions"]}
    local_actions = {str(item["id"]): item for item in local["actions"]}
    comparisons: list[dict[str, Any]] = []
    first_divergence: dict[str, Any] | None = None
    for action_id in sorted(full_actions):
        local_action = local_actions[action_id]
        full_action = full_actions[action_id]
        visual_delta = float(local_action["visual_distance_m"]) - float(
            full_action["visual_distance_m"]
        )
        pass_match = bool(local_action["pass"]) == bool(full_action["pass"])
        visual_match = abs(visual_delta) <= TOL
        local_cause = (local_action.get("cause") or {}).get("main")
        full_cause = (full_action.get("cause") or {}).get("main")
        cause_match = local_cause == full_cause
        match = pass_match and visual_match and cause_match
        record = {
            "action_id": action_id,
            "segment_id": full_action["segment_id"],
            "local_visual_distance_m": local_action["visual_distance_m"],
            "full_visual_distance_m": full_action["visual_distance_m"],
            "visual_delta_m": visual_delta,
            "local_pass": local_action["pass"],
            "full_pass": full_action["pass"],
            "local_cause": local_cause,
            "full_cause": full_cause,
            "match": match,
            "reused_locally": action_id in local["recompute"]["reused_actions"],
        }
        comparisons.append(record)
        if not match and first_divergence is None:
            attribution = "unexpected_numeric_or_model_divergence"
            if record["reused_locally"]:
                attribution = "stale_reuse"
            if action_id not in scope["actions"]:
                attribution = "invalidation_gap"
            first_divergence = {
                "node_type": "action",
                "node_id": action_id,
                "attribution": attribution,
                "details": record,
            }

    full_segments = {str(item["id"]): item for item in full["segments"]}
    local_segments = {str(item["id"]): item for item in local["segments"]}
    segment_comparisons: list[dict[str, Any]] = []
    for segment_id in sorted(full_segments):
        full_segment = full_segments[segment_id]
        local_segment = local_segments[segment_id]
        paths = _diff_values(local_segment["samples"], full_segment["samples"])
        record = {
            "segment_id": segment_id,
            "sample_count": len(full_segment["samples"]),
            "match": not paths,
            "first_diff_path": paths[0] if paths else None,
            "reused_locally": segment_id in local["recompute"]["reused_segments"],
        }
        segment_comparisons.append(record)
        if paths and first_divergence is None:
            attribution = "stale_reuse" if record["reused_locally"] else "unexpected_numeric_or_model_divergence"
            if segment_id not in scope["segments"]:
                attribution = "invalidation_gap"
            first_divergence = {
                "node_type": "segment",
                "node_id": segment_id,
                "attribution": attribution,
                "details": record,
            }

    matches = first_divergence is None
    result = {
        "matches": matches,
        "first_divergence": first_divergence,
        "node_comparisons": comparisons,
        "segment_comparisons": segment_comparisons,
        "reused_segments": local["recompute"]["reused_segments"],
        "recomputed_segments": local["recompute"]["recomputed_segments"],
        "reused_actions": local["recompute"]["reused_actions"],
        "recomputed_actions": local["recompute"]["recomputed_actions"],
    }
    if not matches:
        result["error"] = {
            "code": "DIVE-E015",
            "name": "LOCAL_FULL_DIVERGENCE",
            "message": "局部重算与全量重算出现逐节点分歧",
        }
    return result


def _verification(
    baseline: dict[str, Any],
    revised: dict[str, Any],
    scope: dict[str, Any],
) -> dict[str, Any]:
    observed_segments = set(_segment_changes(baseline, revised))
    observed_actions = set(_action_changes(baseline, revised))
    declared_segments = set(scope["segments"])
    declared_actions = set(scope["actions"])
    missing_segments = sorted(observed_segments - declared_segments)
    extra_segments = sorted(declared_segments - observed_segments)
    missing_actions = sorted(observed_actions - declared_actions)
    extra_actions = sorted(declared_actions - observed_actions)
    matches = not (missing_segments or extra_segments or missing_actions or extra_actions)
    result = {
        "matches": matches,
        "declared_segments": sorted(declared_segments),
        "observed_changed_segments": sorted(observed_segments),
        "declared_actions": sorted(declared_actions),
        "observed_changed_actions": sorted(observed_actions),
        "missing_segments": missing_segments,
        "extra_segments": extra_segments,
        "missing_actions": missing_actions,
        "extra_actions": extra_actions,
    }
    if not matches:
        result["error"] = {
            "code": "DIVE-E014",
            "name": "INVALIDATION_MISMATCH",
            "message": "失效范围与独立逐点差异推演不符",
        }
    return result


def build_revision_report(
    project: dict[str, Any],
    revisions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Apply revisions, map per-revision scope, and verify local recompute."""
    validate_project(project)
    validate_revision_entries(project, revisions)
    state = deep_copy(project)
    revision_records: list[dict[str, Any]] = []
    union_segments: set[str] = set()
    union_actions: set[str] = set()
    union_zones: set[str] = set()

    for revision in revisions:
        try:
            new_state = apply_revision(state, revision)
            validate_project(new_state, check_revisions=False)
        except BusinessError as exc:
            if exc.code in {"DIVE-E012", "DIVE-E013"}:
                raise
            raise fail(
                "DIVE-E013",
                f"修订 {revision.get('id')} 使工程失去业务合法性: {exc.message}",
                revision=revision.get("id"),
                original_code=exc.code,
                original_name=exc.name,
                original_details=exc.details,
            ) from exc

        scope = _revision_scope(state, new_state, revision)
        revision_records.append(scope)
        union_segments.update(record["id"] for record in scope["affected_segments"])
        union_actions.update(record["id"] for record in scope["affected_actions"])
        union_zones.update(scope["affected_zone_ids"])
        state = new_state

    final_scope = {
        "segments": sorted(union_segments),
        "actions": sorted(union_actions),
        "zone_ids": sorted(union_zones),
    }

    baseline_sim = simulate_project(project)
    full_sim = simulate_project(state)
    local_sim = simulate_project(
        state,
        reuse=baseline_sim,
        affected_segments=union_segments,
        affected_actions=union_actions,
    )
    local_vs_full = _compare_simulations(local_sim, full_sim, final_scope)
    verification = _verification(project, state, final_scope)

    per_revision_map = []
    for record in revision_records:
        per_revision_map.append(
            {
                "revision_id": record["id"],
                "type": record["type"],
                "target_id": record["target_id"],
                "segments": record["affected_segments"],
                "actions": record["affected_actions"],
                "zone_ids": record["affected_zone_ids"],
                "turbidity_segment_mapping": record["turbidity_segment_mapping"],
                "dependency_closure": record["dependency_closure"],
            }
        )

    status = "ok"
    errors = []
    if not local_vs_full["matches"]:
        status = "divergence"
        errors.append(local_vs_full["error"])
    if not verification["matches"]:
        status = "divergence"
        errors.append(verification["error"])

    return {
        "schema_version": "1.0",
        "document": "dive.revision_report",
        "project_id": project["project_id"],
        "seed": project["seed"],
        "status": status,
        "errors": errors,
        "revisions": revision_records,
        "per_revision_mapping": per_revision_map,
        "union_scope": final_scope,
        "invalidation_verification": verification,
        "local_vs_full": local_vs_full,
        "revised_summary": full_sim["summary"],
    }
