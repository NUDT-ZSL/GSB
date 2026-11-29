from __future__ import annotations

from copy import deepcopy
import math
from typing import Any

from .camera import Camera
from .errors import BusinessCode, ValidationFailure, diagnostic
from .evaluation import (
    _visibility_sample_positions,
    evaluate_project,
    summarize_output,
)
from .scene import Scene
from .timeline import build_timeline
from .util import canonical_fingerprint, finite_number
from .validation import validate_project


def _revision_failure(message: str, path: str) -> ValidationFailure:
    return ValidationFailure(
        [diagnostic(BusinessCode.REVISION_INVALID, message, path)]
    )


def _load_revision_list(revision: Any) -> list[dict[str, Any]]:
    if isinstance(revision, list):
        revisions = revision
    elif isinstance(revision, dict) and isinstance(revision.get("revisions"), list):
        revisions = revision["revisions"]
    else:
        raise _revision_failure(
            "revision document must be an array or an object with revisions",
            "$",
        )
    for index, item in enumerate(revisions):
        if not isinstance(item, dict):
            raise _revision_failure(
                "each revision must be an object", f"revisions[{index}]"
            )
    return revisions


def apply_revisions(
    project: dict[str, Any], revision_document: Any
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    revisions = _load_revision_list(revision_document)
    revised = deepcopy(project)
    steps = {step["step_id"]: step for step in revised["steps"]}
    equipment = {
        item["equipment_id"]: item for item in revised["equipment"]
    }
    cameras = {item["camera_id"]: item for item in revised["cameras"]}
    normalized = []
    for index, revision in enumerate(revisions):
        path = f"revisions[{index}]"
        kind = revision.get("kind", revision.get("type"))
        if not isinstance(kind, str) or not kind:
            raise _revision_failure(
                "revision kind must be a non-empty string",
                f"{path}.kind",
            )
        if kind in ("step_duration", "step_timing"):
            step_id = revision.get("step_id")
            if (
                not isinstance(step_id, int)
                or isinstance(step_id, bool)
                or step_id not in steps
            ):
                raise _revision_failure(
                    f"unknown step_id for duration revision: {step_id}",
                    f"{path}.step_id",
                )
            duration = revision.get("duration_seconds")
            if not finite_number(duration) or float(duration) <= 0:
                raise _revision_failure(
                    "duration_seconds must be a positive finite number",
                    f"{path}.duration_seconds",
                )
            steps[step_id]["duration_seconds"] = float(duration)
            steps[step_id].pop("duration_weight", None)
            if "budget_seconds" in revision:
                budget = revision["budget_seconds"]
                if not finite_number(budget) or float(budget) <= 0:
                    raise _revision_failure(
                        "budget_seconds must be a positive finite number",
                        f"{path}.budget_seconds",
                    )
                steps[step_id]["budget_seconds"] = float(budget)
            normalized.append(
                {
                    "kind": "step_duration",
                    "step_id": step_id,
                    "duration_seconds": float(duration),
                    "budget_seconds": revision.get("budget_seconds"),
                }
            )
        elif kind in ("equipment_pose", "equipment_transform"):
            equipment_id = revision.get("equipment_id")
            if (
                not isinstance(equipment_id, str)
                or equipment_id not in equipment
            ):
                raise _revision_failure(
                    f"unknown equipment_id: {equipment_id}",
                    f"{path}.equipment_id",
                )
            pose = equipment[equipment_id].setdefault("pose", {})
            if "pose" in revision:
                if not isinstance(revision["pose"], dict):
                    raise _revision_failure(
                        "pose revision must be an object", f"{path}.pose"
                    )
                pose.update(deepcopy(revision["pose"]))
            if "position" in revision:
                pose["position"] = deepcopy(revision["position"])
            if "rotation_deg" in revision:
                pose["rotation_deg"] = deepcopy(revision["rotation_deg"])
            if not any(key in revision for key in ("pose", "position", "rotation_deg")):
                raise _revision_failure(
                    "equipment pose revision requires pose, position, or rotation_deg",
                    path,
                )
            if "bounds" in revision:
                equipment[equipment_id]["bounds"] = deepcopy(revision["bounds"])
            if "bounds_space" in revision:
                equipment[equipment_id]["bounds_space"] = revision["bounds_space"]
            normalized.append(
                {
                    "kind": "equipment_pose",
                    "equipment_id": equipment_id,
                    "pose": deepcopy(pose),
                }
            )
        elif kind in ("camera", "camera_parameters"):
            camera_id = revision.get("camera_id")
            if not isinstance(camera_id, str) or camera_id not in cameras:
                raise _revision_failure(
                    f"unknown camera_id: {camera_id}",
                    f"{path}.camera_id",
                )
            changes = revision.get("changes", {})
            if not isinstance(changes, dict):
                raise _revision_failure(
                    "camera changes must be an object", f"{path}.changes"
                )
            allowed = {
                "position",
                "target",
                "up",
                "fov_deg",
                "aspect",
                "student_pose",
            }
            applied = {}
            for key, value in {**changes, **{
                key: revision[key]
                for key in revision
                if key in allowed
            }}.items():
                if key not in allowed:
                    continue
                if key == "student_pose":
                    if not isinstance(value, dict):
                        raise _revision_failure(
                            "student_pose revision must be an object",
                            f"{path}.student_pose",
                        )
                    student = cameras[camera_id].setdefault("student_pose", {})
                    student.update(deepcopy(value))
                    applied[key] = deepcopy(student)
                else:
                    cameras[camera_id][key] = deepcopy(value)
                    applied[key] = deepcopy(value)
            if not applied:
                raise _revision_failure(
                    "camera revision did not provide any supported parameter",
                    path,
                )
            normalized.append(
                {
                    "kind": "camera",
                    "camera_id": camera_id,
                    "changes": applied,
                }
            )
        else:
            raise _revision_failure(
                f"unsupported revision kind: {kind}", f"{path}.kind"
            )

    try:
        validate_project(revised)
    except ValidationFailure:
        raise
    return revised, normalized


def _timeline_map(timeline: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {item["step_id"]: item for item in timeline["steps"]}


def _schedule_signature(item: dict[str, Any]) -> tuple:
    return (
        item["start_seconds"],
        item["end_seconds"],
        item["duration_seconds"],
        item["start_frame"],
        item["end_frame"],
        item["global_start_frame"],
        item["global_end_frame"],
        item["frame_count"],
        item["budget_seconds"],
        item["budget_frames"],
        item["budget_status"],
    )


def _equipment_affects_pair(
    equipment_id: str,
    step_id: int,
    old_step: dict[str, Any],
    new_step: dict[str, Any],
    old_scene: Scene,
    new_scene: Scene,
    camera: Any,
    old_frame_count: int,
    new_frame_count: int,
) -> bool:
    references_equipment = new_step.get("equipment_id") == equipment_id or any(
        item.get("equipment_id") == equipment_id
        for item in new_step["operation_points"]
    )
    if references_equipment:
        return True
    old_entity = old_scene.entities[equipment_id]
    new_entity = new_scene.entities[equipment_id]
    checked_frames = max(old_frame_count, new_frame_count)
    for frame_index in range(checked_frames):
        if frame_index < old_frame_count:
            ratio = (frame_index + 0.5) / old_frame_count
            for sample in _visibility_sample_positions(old_step, old_scene, ratio):
                if old_scene.entity_hits_segment(old_entity, camera.position, sample):
                    return True
        if frame_index < new_frame_count:
            ratio = (frame_index + 0.5) / new_frame_count
            for sample in _visibility_sample_positions(new_step, new_scene, ratio):
                if new_scene.entity_hits_segment(new_entity, camera.position, sample):
                    return True
    return False


def compute_closure(
    old_project: dict[str, Any],
    new_project: dict[str, Any],
    revisions: list[dict[str, Any]],
) -> dict[str, Any]:
    old_timeline = build_timeline(old_project)
    new_timeline = build_timeline(new_project)
    old_by_id = _timeline_map(old_timeline)
    new_by_id = _timeline_map(new_timeline)
    step_order = [step["step_id"] for step in new_project["steps"]]
    camera_order = [camera["camera_id"] for camera in new_project["cameras"]]

    changed_steps = set()
    for step_id in step_order:
        if _schedule_signature(old_by_id[step_id]) != _schedule_signature(
            new_by_id[step_id]
        ):
            changed_steps.add(step_id)
    changed_cameras = {
        revision["camera_id"]
        for revision in revisions
        if revision["kind"] == "camera"
    }
    changed_equipment = {
        revision["equipment_id"]
        for revision in revisions
        if revision["kind"] == "equipment_pose"
    }
    for revision in revisions:
        if revision["kind"] == "step_duration":
            changed_steps.add(revision["step_id"])

    old_steps = {step["step_id"]: step for step in old_project["steps"]}
    new_steps = {step["step_id"]: step for step in new_project["steps"]}
    old_scene = Scene(old_project) if changed_equipment else None
    new_scene = Scene(new_project) if changed_equipment else None
    cameras = {
        camera["camera_id"]: Camera.from_dict(camera)
        for camera in old_project["cameras"]
    }
    affected_pairs: set[tuple[int, str]] = set()
    for step_id in step_order:
        for camera_id in camera_order:
            if step_id in changed_steps or camera_id in changed_cameras:
                affected_pairs.add((step_id, camera_id))
                continue
            for equipment_id in changed_equipment:
                if _equipment_affects_pair(
                    equipment_id,
                    step_id,
                    old_steps[step_id],
                    new_steps[step_id],
                    old_scene,
                    new_scene,
                    cameras[camera_id],
                    old_by_id[step_id]["frame_count"],
                    new_by_id[step_id]["frame_count"],
                ):
                    affected_pairs.add((step_id, camera_id))
                    break

    ordered_pairs = [
        (step_id, camera_id)
        for step_id in step_order
        for camera_id in camera_order
        if (step_id, camera_id) in affected_pairs
    ]
    affected_step_ids = {
        step_id for step_id, _ in affected_pairs
    }
    affected_camera_ids = {
        camera_id for _, camera_id in affected_pairs
    }
    reasons = []
    for revision in revisions:
        if revision["kind"] == "step_duration":
            reasons.append(
                {
                    "kind": "step_duration",
                    "step_id": revision["step_id"],
                    "propagation": "step and downstream integer frame windows",
                }
            )
        elif revision["kind"] == "equipment_pose":
            reasons.append(
                {
                    "kind": "equipment_pose",
                    "equipment_id": revision["equipment_id"],
                    "propagation": (
                        "referencing steps, grip targets, and old/new occlusion rays"
                    ),
                }
            )
        elif revision["kind"] == "camera":
            reasons.append(
                {
                    "kind": "camera",
                    "camera_id": revision["camera_id"],
                    "propagation": "all steps observed by this camera",
                }
            )
    if changed_steps:
        reasons.append(
            {
                "kind": "timeline_shift",
                "steps": [
                    step_id for step_id in step_order if step_id in changed_steps
                ],
                "propagation": "integer frame windows changed by cumulative scheduling",
            }
        )
    return {
        "steps": [step_id for step_id in step_order if step_id in affected_step_ids],
        "cameras": [
            camera_id
            for camera_id in camera_order
            if camera_id in affected_camera_ids
        ],
        "pairs": [
            {"step_id": step_id, "camera_id": camera_id}
            for step_id, camera_id in ordered_pairs
        ],
        "pair_count": len(ordered_pairs),
        "reasons": reasons,
    }


def _index_results(
    results: list[dict[str, Any]],
) -> dict[tuple[int, str], dict[str, Any]]:
    return {
        (item["step_id"], item["camera_id"]): item
        for item in results
    }


def merge_incremental_results(
    new_project: dict[str, Any],
    base_output: dict[str, Any],
    partial_output: dict[str, Any],
    closure: dict[str, Any],
    revisions: list[dict[str, Any]],
) -> dict[str, Any]:
    new_timeline = partial_output["timeline"]
    old_timeline_by_id = _timeline_map(base_output["timeline"])
    changed_steps = {
        step_id
        for step_id in [step["step_id"] for step in new_project["steps"]]
        if _schedule_signature(
            _timeline_map(base_output["timeline"])[step_id]
        )
        != _schedule_signature(_timeline_map(new_timeline)[step_id])
    }
    changed_steps.update(
        revision["step_id"]
        for revision in revisions
        if revision["kind"] == "step_duration"
    )
    merged_timeline_steps = []
    for timeline_step in new_timeline["steps"]:
        step_id = timeline_step["step_id"]
        if step_id in changed_steps:
            merged_timeline_steps.append(deepcopy(timeline_step))
        else:
            merged_timeline_steps.append(deepcopy(old_timeline_by_id[step_id]))
    merged_timeline = deepcopy(new_timeline)
    merged_timeline["steps"] = merged_timeline_steps

    affected_pair_set = {
        (item["step_id"], item["camera_id"]) for item in closure["pairs"]
    }
    base_visibility = _index_results(base_output["visibility"]["results"])
    partial_visibility = _index_results(partial_output["visibility"]["results"])
    base_reachability = _index_results(base_output["reachability"]["results"])
    partial_reachability = _index_results(partial_output["reachability"]["results"])
    base_causes = _index_results(base_output["visibility_causes"])
    partial_causes = _index_results(partial_output["visibility_causes"])
    merged_visibility = []
    merged_reachability = []
    merged_causes = []
    for step in new_project["steps"]:
        for camera in new_project["cameras"]:
            key = (step["step_id"], camera["camera_id"])
            if key in affected_pair_set:
                merged_visibility.append(deepcopy(partial_visibility[key]))
                merged_reachability.append(deepcopy(partial_reachability[key]))
                if key in partial_causes:
                    merged_causes.append(deepcopy(partial_causes[key]))
            else:
                merged_visibility.append(deepcopy(base_visibility[key]))
                merged_reachability.append(deepcopy(base_reachability[key]))
                if key in base_causes:
                    merged_causes.append(deepcopy(base_causes[key]))

    output = {
        "ok": True,
        "schema_version": 1,
        "mode": "incremental",
        "project_id": new_project["project_id"],
        "project_seed": new_project["seed"],
        "project_fingerprint": canonical_fingerprint(new_project),
        "timeline": merged_timeline,
        "visibility": {
            "classification": deepcopy(partial_output["visibility"]["classification"]),
            "results": merged_visibility,
        },
        "visibility_causes": merged_causes,
        "reachability": {
            "cause_order": list(partial_output["reachability"]["cause_order"]),
            "results": merged_reachability,
        },
        "closure": closure,
        "reuse": {
            "recomputed_pairs": len(affected_pair_set),
            "reused_pairs": len(merged_visibility) - len(affected_pair_set),
            "recomputed_steps": len(
                {step_id for step_id, _ in affected_pair_set}
            ),
            "reused_steps": len(new_project["steps"])
            - len({step_id for step_id, _ in affected_pair_set}),
            "strategy": (
                "only closure step-camera pairs are evaluated; all other pair "
                "results are copied from the base result"
            ),
        },
    }
    output["summary"] = summarize_output(new_project, output)
    return output


def build_incremental(
    project: dict[str, Any],
    revision_document: Any,
    base_output: dict[str, Any] | None = None,
) -> dict[str, Any]:
    validate_project(project)
    revised, revisions = apply_revisions(project, revision_document)
    if base_output is not None:
        if not isinstance(base_output, dict):
            raise ValidationFailure(
                [
                    diagnostic(
                        BusinessCode.RESULT_CACHE_INVALID,
                        "base result must be a JSON object",
                        "$",
                    )
                ]
            )
        expected_fingerprint = canonical_fingerprint(project)
        if base_output.get("project_fingerprint") != expected_fingerprint:
            raise ValidationFailure(
                [
                    diagnostic(
                        BusinessCode.RESULT_CACHE_INVALID,
                        "base result fingerprint does not match the base project",
                        "project_fingerprint",
                    )
                ]
            )
        if (
            "timeline" not in base_output
            or "visibility" not in base_output
            or "reachability" not in base_output
        ):
            raise ValidationFailure(
                [
                    diagnostic(
                        BusinessCode.RESULT_CACHE_INVALID,
                        "base result is missing timeline, visibility, or reachability",
                        "$",
                    )
                ]
            )
        expected_pairs = {
            (step["step_id"], camera["camera_id"])
            for step in project["steps"]
            for camera in project["cameras"]
        }
        visible_pairs = {
            (item.get("step_id"), item.get("camera_id"))
            for item in base_output["visibility"].get("results", [])
        }
        reachability_pairs = {
            (item.get("step_id"), item.get("camera_id"))
            for item in base_output["reachability"].get("results", [])
        }
        if visible_pairs != expected_pairs or reachability_pairs != expected_pairs:
            raise ValidationFailure(
                [
                    diagnostic(
                        BusinessCode.RESULT_CACHE_INVALID,
                        "base result does not cover every step-camera pair",
                        "$",
                    )
                ]
            )
        base = base_output
    else:
        base = evaluate_project(project)
    closure = compute_closure(project, revised, revisions)
    selected = {(item["step_id"], item["camera_id"]) for item in closure["pairs"]}
    partial = evaluate_project(revised, selected_pairs=selected)
    output = merge_incremental_results(revised, base, partial, closure, revisions)
    output["revisions"] = revisions
    return output


def _compare_value(a: Any, b: Any) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None:
            return a == b
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)
    return a == b


def _first_field_divergence(
    expected: dict[str, Any],
    actual: dict[str, Any],
    fields: list[str],
) -> tuple[str, Any, Any] | None:
    for field in fields:
        expected_value = expected.get(field)
        actual_value = actual.get(field)
        if not _compare_value(expected_value, actual_value):
            return field, expected_value, actual_value
    return None


def verify_incremental(
    project: dict[str, Any], revision_document: Any
) -> dict[str, Any]:
    validate_project(project)
    revised, revisions = apply_revisions(project, revision_document)
    full = evaluate_project(revised)
    incremental = build_incremental(project, revision_document)
    first_divergence = None

    expected_timeline = _timeline_map(full["timeline"])
    actual_timeline = _timeline_map(incremental["timeline"])
    timeline_fields = [
        "start_seconds",
        "end_seconds",
        "duration_seconds",
        "start_frame",
        "end_frame",
        "global_start_frame",
        "global_end_frame",
        "frame_count",
        "budget_seconds",
        "budget_frames",
        "budget_status",
        "deviation_frames",
        "over_budget_frames",
        "surplus_frames",
    ]
    for step in revised["steps"]:
        step_id = step["step_id"]
        divergence = _first_field_divergence(
            expected_timeline[step_id],
            actual_timeline[step_id],
            timeline_fields,
        )
        if divergence is not None:
            field, expected_value, actual_value = divergence
            first_divergence = {
                "source": "timeline",
                "step_id": step_id,
                "camera_id": None,
                "field": f"timeline.{field}",
                "expected": expected_value,
                "actual": actual_value,
            }
            break

    expected_visibility = _index_results(full["visibility"]["results"])
    actual_visibility = _index_results(incremental["visibility"]["results"])
    expected_reachability = _index_results(full["reachability"]["results"])
    actual_reachability = _index_results(incremental["reachability"]["results"])
    expected_causes = _index_results(full["visibility_causes"])
    actual_causes = _index_results(incremental["visibility_causes"])
    visibility_fields = [
        "status",
        "total_frames",
        "visible_frames",
        "visible_frame_ratio",
        "visible_sample_count",
        "sample_count",
        "visible_sample_ratio",
        "dominant_blocker",
        "frame_blocker_counts",
        "sample_blocker_counts",
    ]
    cause_fields = [
        "primary_cause",
        "secondary_cause",
        "allocation_basis",
        "cause_allocations",
    ]
    reachability_fields = [
        "status",
        "hand_out_of_reach",
        "maximum_hand_distance_m",
        "hand_overreach_m",
        "grip_available",
        "grip_unreachable",
        "nearest_grip_distance_m",
        "grip_overreach_m",
        "main_reason",
    ]
    if first_divergence is None:
        for step in revised["steps"]:
            for camera in revised["cameras"]:
                key = (step["step_id"], camera["camera_id"])
                divergence = _first_field_divergence(
                    expected_visibility[key],
                    actual_visibility[key],
                    visibility_fields,
                )
                if divergence is not None:
                    field, expected_value, actual_value = divergence
                    first_divergence = {
                        "source": "visibility",
                        "step_id": key[0],
                        "camera_id": key[1],
                        "field": f"visibility.{field}",
                        "expected": expected_value,
                        "actual": actual_value,
                    }
                    break
                expected_cause = expected_causes.get(key)
                actual_cause = actual_causes.get(key)
                if (expected_cause is None) != (actual_cause is None):
                    first_divergence = {
                        "source": "visibility_cause",
                        "step_id": key[0],
                        "camera_id": key[1],
                        "field": "visibility_causes.presence",
                        "expected": expected_cause is not None,
                        "actual": actual_cause is not None,
                    }
                    break
                if expected_cause is not None and actual_cause is not None:
                    divergence = _first_field_divergence(
                        expected_cause, actual_cause, cause_fields
                    )
                    if divergence is not None:
                        field, expected_value, actual_value = divergence
                        first_divergence = {
                            "source": "visibility_cause",
                            "step_id": key[0],
                            "camera_id": key[1],
                            "field": f"visibility_causes.{field}",
                            "expected": expected_value,
                            "actual": actual_value,
                        }
                        break
                divergence = _first_field_divergence(
                    expected_reachability[key],
                    actual_reachability[key],
                    reachability_fields,
                )
                if divergence is not None:
                    field, expected_value, actual_value = divergence
                    first_divergence = {
                        "source": "reachability",
                        "step_id": key[0],
                        "camera_id": key[1],
                        "field": f"reachability.{field}",
                        "expected": expected_value,
                        "actual": actual_value,
                    }
                    break
            if first_divergence is not None:
                break

    consistent = first_divergence is None
    return {
        "ok": True,
        "schema_version": 1,
        "mode": "verify",
        "project_id": project["project_id"],
        "consistent": consistent,
        "conclusion": (
            "incremental results match full recomputation"
            if consistent
            else "incremental results diverge from full recomputation"
        ),
        "first_divergence": first_divergence,
        "checked": {
            "steps": len(revised["steps"]),
            "cameras": len(revised["cameras"]),
            "step_camera_pairs": len(revised["steps"]) * len(revised["cameras"]),
            "timeline_steps": len(revised["steps"]),
            "visibility_pairs": len(full["visibility"]["results"]),
            "visibility_causes": len(full["visibility_causes"]),
            "reachability_pairs": len(full["reachability"]["results"]),
        },
        "closure": incremental["closure"],
        "reuse": incremental["reuse"],
        "revisions": revisions,
    }
