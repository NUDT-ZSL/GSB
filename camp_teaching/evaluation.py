from __future__ import annotations

from collections import Counter
from typing import Any

import numpy as np

from .camera import Camera
from .scene import Scene
from .timeline import build_timeline
from .util import canonical_fingerprint, rounded


CAUSE_PRIORITY = {
    "tent_body": 0,
    "support_pole": 1,
    "campground_slope": 2,
    "tree_rock_obstacle": 3,
    "outside_field_of_view": 4,
    "duration_over_budget": 5,
}


def _hand_point(step: dict[str, Any], ratio: float) -> np.ndarray:
    trajectory = step["hand_trajectory"]
    ratios = np.asarray([point["time_ratio"] for point in trajectory], dtype=np.float64)
    positions = np.asarray([point["position"] for point in trajectory], dtype=np.float64)
    value = float(np.clip(ratio, 0.0, 1.0))
    return np.asarray(
        [np.interp(value, ratios, positions[:, axis]) for axis in range(3)],
        dtype=np.float64,
    )


def _operation_points(step: dict[str, Any], scene: Scene) -> list[np.ndarray]:
    points = []
    for operation in step["operation_points"]:
        equipment_id = operation.get("equipment_id")
        if equipment_id is None:
            points.append(np.asarray(operation["position"], dtype=np.float64))
        else:
            entity = scene.entities[equipment_id]
            points.append(entity.world_point(operation["local_position"]))
    return points


def _visibility_sample_positions(
    step: dict[str, Any], scene: Scene, ratio: float
) -> list[np.ndarray]:
    return [_hand_point(step, ratio), *_operation_points(step, scene)]


def _dominant_reason(reasons: list[str | None]) -> str | None:
    blocked = [reason for reason in reasons if reason is not None]
    if not blocked:
        return None
    counts = Counter(blocked)
    return min(
        counts,
        key=lambda reason: (-counts[reason], CAUSE_PRIORITY.get(reason, 99), reason),
    )


def evaluate_visibility_pair(
    project: dict[str, Any],
    step: dict[str, Any],
    timeline_step: dict[str, Any],
    camera: Camera,
    scene: Scene,
) -> dict[str, Any]:
    frame_blocker_counts: Counter[str] = Counter()
    sample_blocker_counts: Counter[str] = Counter()
    visible_frames = 0
    sample_visible_count = 0
    sample_total_count = 0
    frame_count = int(timeline_step["frame_count"])

    for frame_offset in range(frame_count):
        ratio = (frame_offset + 0.5) / frame_count
        samples = _visibility_sample_positions(step, scene, ratio)
        reasons: list[str | None] = []
        for sample in samples:
            sample_total_count += 1
            if not camera.point_in_fov(sample):
                reasons.append("outside_field_of_view")
                continue
            hit = scene.first_blocker(camera.position, sample)
            if hit is None:
                reasons.append(None)
                sample_visible_count += 1
            else:
                reasons.append(hit.category)
        for reason in reasons:
            if reason is not None:
                sample_blocker_counts[reason] += 1
        frame_reason = _dominant_reason(reasons)
        if frame_reason is None:
            visible_frames += 1
        else:
            frame_blocker_counts[frame_reason] += 1

    visible_ratio = visible_frames / frame_count
    sample_ratio = (
        sample_visible_count / sample_total_count if sample_total_count else 0.0
    )
    thresholds = project["thresholds"]
    visible_threshold = float(thresholds["visible_frame_ratio"])
    partial_threshold = float(thresholds["partial_frame_ratio"])
    if visible_ratio >= visible_threshold:
        status = "visible"
    elif visible_ratio >= partial_threshold:
        status = "partially_visible"
    else:
        status = "invisible"
    dominant = _dominant_reason(
        [
            reason
            for reason, count in frame_blocker_counts.items()
            for _ in range(count)
        ]
    )
    return {
        "step_id": step["step_id"],
        "camera_id": camera.camera_id,
        "status": status,
        "total_frames": frame_count,
        "visible_frames": visible_frames,
        "visible_frame_ratio": rounded(visible_ratio),
        "visible_sample_count": sample_visible_count,
        "sample_count": sample_total_count,
        "visible_sample_ratio": rounded(sample_ratio),
        "dominant_blocker": dominant,
        "frame_blocker_counts": dict(sorted(frame_blocker_counts.items())),
        "sample_blocker_counts": dict(sorted(sample_blocker_counts.items())),
        "thresholds": {
            "visible_frame_ratio": visible_threshold,
            "partial_frame_ratio": partial_threshold,
        },
    }


def build_visibility_cause(
    visibility: dict[str, Any], timeline_step: dict[str, Any]
) -> dict[str, Any] | None:
    if visibility["status"] == "visible":
        return None
    total_frames = visibility["total_frames"]
    duration_excess_frames = int(timeline_step["over_budget_frames"])
    allocations = []
    kind_by_cause = {
        "tent_body": "occlusion",
        "support_pole": "occlusion",
        "campground_slope": "occlusion",
        "tree_rock_obstacle": "occlusion",
        "outside_field_of_view": "framing",
        "duration_over_budget": "duration",
    }
    for cause, blocked_frames in visibility["frame_blocker_counts"].items():
        weight = blocked_frames / total_frames if total_frames else 0.0
        allocations.append(
            {
                "cause": cause,
                "kind": kind_by_cause.get(cause, "unknown"),
                "allocation_weight": rounded(weight),
                "blocked_frames": blocked_frames,
                "blocked_samples": visibility["sample_blocker_counts"].get(cause, 0),
                "duration_excess_frames": 0,
            }
        )
    if duration_excess_frames > 0:
        allocations.append(
            {
                "cause": "duration_over_budget",
                "kind": "duration",
                "allocation_weight": rounded(duration_excess_frames / total_frames),
                "blocked_frames": 0,
                "blocked_samples": 0,
                "duration_excess_frames": duration_excess_frames,
            }
        )
    allocations.sort(
        key=lambda item: (
            -item["allocation_weight"],
            CAUSE_PRIORITY.get(item["cause"], 99),
            item["cause"],
        )
    )
    primary = allocations[0]["cause"] if allocations else None
    secondary = allocations[1]["cause"] if len(allocations) > 1 else None
    return {
        "step_id": visibility["step_id"],
        "camera_id": visibility["camera_id"],
        "status": visibility["status"],
        "primary_cause": primary,
        "secondary_cause": secondary,
        "allocation_basis": {
            "ranking_rule": (
                "descending allocation weight; ties follow blocker category order, "
                "then duration_over_budget"
            ),
            "total_frames": total_frames,
            "visible_frames": visibility["visible_frames"],
            "frame_blocker_counts": visibility["frame_blocker_counts"],
            "sample_blocker_counts": visibility["sample_blocker_counts"],
            "duration_excess_frames": duration_excess_frames,
        },
        "cause_allocations": allocations,
    }


def _grip_targets(
    step: dict[str, Any], scene: Scene
) -> tuple[list[str], np.ndarray]:
    equipment_ids: list[str] = []
    if step.get("equipment_id") is not None:
        equipment_ids.append(step["equipment_id"])
    for operation in step["operation_points"]:
        equipment_id = operation.get("equipment_id")
        if equipment_id is not None and equipment_id not in equipment_ids:
            equipment_ids.append(equipment_id)
    points = []
    for equipment_id in equipment_ids:
        grip_points = scene.entities[equipment_id].world_grip_points()
        if grip_points.size:
            points.extend(grip_points)
    targets = np.asarray(points, dtype=np.float64)
    if targets.size == 0:
        targets = np.empty((0, 3), dtype=np.float64)
    return equipment_ids, targets


def evaluate_reachability_pair(
    project: dict[str, Any],
    step: dict[str, Any],
    camera: Camera,
    scene: Scene,
) -> dict[str, Any]:
    trajectory = step["hand_trajectory"]
    hand_points = np.asarray(
        [point["position"] for point in trajectory], dtype=np.float64
    )
    distances = np.linalg.norm(hand_points - camera.reach_origin, axis=1)
    maximum_hand_distance = float(np.max(distances))
    tolerance = float(project["thresholds"]["reach_tolerance_m"])
    hand_overreach = max(0.0, maximum_hand_distance - camera.arm_reach_m)
    out_of_reach = hand_overreach > tolerance

    grip_ratio = float(step.get("grip_time_ratio", 1.0))
    grip_hand = _hand_point(step, grip_ratio)
    equipment_ids, grip_targets = _grip_targets(step, scene)
    grip_available = grip_targets.shape[0] > 0
    if grip_available:
        grip_distances = np.linalg.norm(grip_targets - grip_hand, axis=1)
        nearest_grip_distance = float(np.min(grip_distances))
        grip_overreach = max(0.0, nearest_grip_distance - camera.grip_reach_m)
        grip_unreachable = grip_overreach > tolerance
    else:
        nearest_grip_distance = None
        grip_overreach = 0.0
        grip_unreachable = False

    cause_order = ["hand_out_of_reach", "grip_unreachable"]
    failed = []
    if out_of_reach:
        failed.append("hand_out_of_reach")
    if grip_unreachable:
        failed.append("grip_unreachable")
    main_reason = failed[0] if failed else None
    if out_of_reach and grip_unreachable:
        status = "out_of_reach_and_grip_unreachable"
    elif out_of_reach:
        status = "out_of_reach"
    elif grip_unreachable:
        status = "grip_unreachable"
    else:
        status = "ok"

    return {
        "step_id": step["step_id"],
        "camera_id": camera.camera_id,
        "status": status,
        "hand_out_of_reach": out_of_reach,
        "maximum_hand_distance_m": rounded(maximum_hand_distance),
        "arm_reach_m": camera.arm_reach_m,
        "hand_overreach_m": rounded(hand_overreach),
        "grip_available": grip_available,
        "grip_equipment_ids": equipment_ids,
        "grip_unreachable": grip_unreachable,
        "nearest_grip_distance_m": (
            rounded(nearest_grip_distance)
            if nearest_grip_distance is not None
            else None
        ),
        "grip_reach_m": camera.grip_reach_m,
        "grip_overreach_m": rounded(grip_overreach),
        "main_reason": main_reason,
        "cause_order": cause_order,
    }


def _ordered_pairs(
    steps: list[dict[str, Any]],
    cameras: list[Camera],
    selected_pairs: set[tuple[int, str]] | None,
) -> list[tuple[dict[str, Any], Camera]]:
    pairs = []
    for step in steps:
        for camera in cameras:
            key = (step["step_id"], camera.camera_id)
            if selected_pairs is None or key in selected_pairs:
                pairs.append((step, camera))
    return pairs


def evaluate_project(
    project: dict[str, Any],
    selected_pairs: set[tuple[int, str]] | None = None,
) -> dict[str, Any]:
    timeline = build_timeline(project)
    scene = Scene(project)
    cameras = [Camera.from_dict(item) for item in project["cameras"]]
    timeline_by_step = {
        item["step_id"]: item for item in timeline["steps"]
    }
    pairs = _ordered_pairs(project["steps"], cameras, selected_pairs)
    visibility_results = []
    reachability_results = []
    visibility_causes = []
    for step, camera in pairs:
        visibility = evaluate_visibility_pair(
            project,
            step,
            timeline_by_step[step["step_id"]],
            camera,
            scene,
        )
        visibility_results.append(visibility)
        cause = build_visibility_cause(visibility, timeline_by_step[step["step_id"]])
        if cause is not None:
            visibility_causes.append(cause)
        reachability_results.append(
            evaluate_reachability_pair(project, step, camera, scene)
        )

    output = {
        "ok": True,
        "schema_version": 1,
        "mode": "full",
        "project_id": project["project_id"],
        "project_seed": project["seed"],
        "project_fingerprint": canonical_fingerprint(project),
        "timeline": timeline,
        "visibility": {
            "classification": {
                "visible": "visible_frame_ratio >= visible_frame_ratio threshold",
                "partially_visible": (
                    "partial_frame_ratio <= visible_frame_ratio < visible threshold"
                ),
                "invisible": "visible_frame_ratio < partial_frame_ratio threshold",
            },
            "results": visibility_results,
        },
        "visibility_causes": visibility_causes,
        "reachability": {
            "cause_order": ["hand_out_of_reach", "grip_unreachable"],
            "results": reachability_results,
        },
    }
    output["summary"] = summarize_output(project, output)
    return output


def summarize_output(project: dict[str, Any], output: dict[str, Any]) -> dict[str, Any]:
    visibility = output["visibility"]["results"]
    reachability = output["reachability"]["results"]
    timeline_steps = output["timeline"]["steps"]
    return {
        "step_count": len(project["steps"]),
        "camera_count": len(project["cameras"]),
        "pair_count": len(project["steps"]) * len(project["cameras"]),
        "evaluated_pair_count": len(visibility),
        "visible_pairs": sum(item["status"] == "visible" for item in visibility),
        "partially_visible_pairs": sum(
            item["status"] == "partially_visible" for item in visibility
        ),
        "invisible_pairs": sum(item["status"] == "invisible" for item in visibility),
        "visibility_cause_count": len(output["visibility_causes"]),
        "reachability_issue_pairs": sum(
            item["status"] != "ok" for item in reachability
        ),
        "over_budget_steps": sum(
            item["budget_status"] == "over_budget" for item in timeline_steps
        ),
        "on_budget_steps": sum(
            item["budget_status"] == "on_budget" for item in timeline_steps
        ),
        "surplus_steps": sum(
            item["budget_status"] == "surplus" for item in timeline_steps
        ),
    }
