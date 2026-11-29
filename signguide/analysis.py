from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable

import numpy as np

from .collision import find_collisions
from .skeleton import evaluate_pose, root_key_name
from .timeline import build_timeline, frame_event_state


def _reach_violations(project: dict[str, Any], pose: dict[str, Any], frame: int) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    reach = project["reach"]
    root_origin = np.asarray(reach["root_origin"], dtype=np.float64)
    root_position = pose["world_positions"][root_key_name(project["skeleton"])]
    root_distance = float(np.linalg.norm(root_position - root_origin))
    root_limit = float(reach["root_limit"])
    if root_distance - root_limit > 1e-9:
        records.append(
            {
                "frame": frame,
                "arm": "both",
                "joint": root_key_name(project["skeleton"]),
                "affected_joints": [reach["left"]["hand"], reach["right"]["hand"]],
                "constraint": "root_displacement",
                "measured": round(root_distance, 12),
                "limit": round(root_limit, 12),
                "excess": round(root_distance - root_limit, 12),
                "cause": "root_displacement",
            }
        )

    for arm_name in ("left", "right"):
        arm = reach[arm_name]
        shoulder = pose["world_positions"][arm["shoulder"]]
        elbow = pose["world_positions"][arm["elbow"]]
        hand = pose["world_positions"][arm["hand"]]
        hand_distance = float(np.linalg.norm(hand - shoulder))
        if hand_distance - float(arm["radius"]) > 1e-9:
            records.append(
                {
                    "frame": frame,
                    "arm": arm_name,
                    "joint": arm["hand"],
                    "affected_joints": [arm["hand"]],
                    "constraint": "arm_reach_radius",
                    "measured": round(hand_distance, 12),
                    "limit": round(float(arm["radius"]), 12),
                    "excess": round(hand_distance - float(arm["radius"]), 12),
                    "cause": "single_joint",
                }
            )
        forearm_distance = float(np.linalg.norm(hand - elbow))
        if forearm_distance - float(arm["forearm_limit"]) > 1e-9:
            records.append(
                {
                    "frame": frame,
                    "arm": arm_name,
                    "joint": arm["hand"],
                    "affected_joints": [arm["hand"]],
                    "constraint": "forearm_length",
                    "measured": round(forearm_distance, 12),
                    "limit": round(float(arm["forearm_limit"]), 12),
                    "excess": round(forearm_distance - float(arm["forearm_limit"]), 12),
                    "cause": "single_joint",
                }
            )
    return records


def _serialize_pose(pose: dict[str, Any]) -> dict[str, Any]:
    return {
        "joint_rotations": {
            name: [float(component) for component in quaternion]
            for name, quaternion in pose["local_rotations"].items()
        },
        "joint_world_rotations": {
            name: [float(component) for component in quaternion]
            for name, quaternion in pose["world_rotations"].items()
        },
        "joint_world_positions": {
            name: [float(component) for component in position]
            for name, position in pose["world_positions"].items()
        },
        "root_translation": [float(component) for component in pose["root_translation"]],
        "hands": {
            name: [float(component) for component in position]
            for name, position in pose["hands"].items()
        },
        "max_rotation_norm_error": float(pose["max_rotation_norm_error"]),
    }


def analyze_frame(
    project: dict[str, Any],
    timeline: dict[str, Any],
    frame: int,
    pose: dict[str, Any],
) -> dict[str, Any]:
    subtitle_id, hotspot_ids = frame_event_state(timeline, frame)
    active_hotspots = set(hotspot_ids)
    segment = timeline["frame_segments"][frame]
    return {
        "frame": frame,
        "time_seconds": frame / float(project["fps"]),
        "segment": dict(segment),
        **_serialize_pose(pose),
        "subtitle": (
            {"event_id": subtitle_id, "active": True}
            if subtitle_id is not None
            else {"event_id": None, "active": False}
        ),
        "hotspot_states": {
            event["hotspot_id"]: event["hotspot_id"] in active_hotspots
            for event in timeline["hotspot_events"]
        },
        "hotspots_active": hotspot_ids,
        "reach_violations": _reach_violations(project, pose, frame),
        "collisions": find_collisions(project, pose, frame),
    }


def analyze_project(
    project: dict[str, Any],
    previous_frames: list[dict[str, Any]] | None = None,
    reuse_predicate: Callable[[int], bool] | None = None,
) -> dict[str, Any]:
    timeline = build_timeline(project)
    frames: list[dict[str, Any]] = []
    provenance: list[str] = []
    for frame in range(timeline["frame_count"]):
        can_reuse = (
            previous_frames is not None
            and frame < len(previous_frames)
            and reuse_predicate is not None
            and reuse_predicate(frame)
        )
        if can_reuse:
            frames.append(deepcopy(previous_frames[frame]))
            provenance.append("reused")
        else:
            pose = evaluate_pose(project, frame)
            frames.append(analyze_frame(project, timeline, frame, pose))
            provenance.append("recomputed")

    collision_records = [record for frame in frames for record in frame["collisions"]]
    reach_records = [record for frame in frames for record in frame["reach_violations"]]
    summary = {
        "project_version": project["version"],
        "frame_count": timeline["frame_count"],
        "timeline_integrity": timeline["integrity"],
        "collision_count": len(collision_records),
        "collision_frame_count": len({record["frame"] for record in collision_records}),
        "max_collision_depth": max((record["depth"] for record in collision_records), default=0.0),
        "reach_violation_count": len(reach_records),
        "reach_roots": sorted({record["cause"] for record in reach_records}),
        "subtitle_suppressed": [
            event["event_id"] for event in timeline["subtitle_events"] if event["suppressed"]
        ],
        "race_decision_count": len(timeline["race_decisions"]),
        "reused_frame_count": provenance.count("reused"),
        "recomputed_frame_count": provenance.count("recomputed"),
    }
    return {
        "project_version": project["version"],
        "timeline": timeline,
        "frames": frames,
        "provenance": provenance,
        "summary": summary,
    }

