from __future__ import annotations

from bisect import bisect_right
from typing import Any

import numpy as np

from .quaternion import multiply, normalize, rotate_vector, slerp


def _bracket(keyframes: list[dict[str, Any]], frame: int) -> tuple[dict[str, Any], dict[str, Any], float]:
    frames = [int(keyframe["frame"]) for keyframe in keyframes]
    if frame <= frames[0]:
        return keyframes[0], keyframes[0], 0.0
    if frame >= frames[-1]:
        return keyframes[-1], keyframes[-1], 0.0
    right_index = bisect_right(frames, frame)
    left = keyframes[right_index - 1]
    right = keyframes[right_index]
    amount = (frame - int(left["frame"])) / float(int(right["frame"]) - int(left["frame"]))
    return left, right, amount


def rotation_at(keyframes: list[dict[str, Any]], frame: int) -> np.ndarray:
    left, right, amount = _bracket(keyframes, frame)
    if left is right or amount <= 0.0:
        return normalize(np.asarray(left["value"], dtype=np.float64))
    return slerp(
        np.asarray(left["value"], dtype=np.float64),
        np.asarray(right["value"], dtype=np.float64),
        amount,
    )


def root_translation_at(keyframes: list[dict[str, Any]], frame: int) -> np.ndarray:
    left, right, amount = _bracket(keyframes, frame)
    if left is right or amount <= 0.0:
        return np.asarray(left["value"], dtype=np.float64)
    start = np.asarray(left["value"], dtype=np.float64)
    end = np.asarray(right["value"], dtype=np.float64)
    return start + (end - start) * amount


def topological_joints(skeleton: dict[str, Any]) -> list[dict[str, Any]]:
    joints = skeleton["joints"]
    by_name = {joint["name"]: joint for joint in joints}
    ordered: list[dict[str, Any]] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(name: str) -> None:
        if name in visited:
            return
        if name in visiting:
            raise ValueError(f"cycle detected in skeleton at joint {name}")
        visiting.add(name)
        joint = by_name[name]
        parent = joint.get("parent")
        if parent is not None:
            visit(parent)
        visiting.remove(name)
        visited.add(name)
        ordered.append(joint)

    for joint in joints:
        visit(joint["name"])
    return ordered


def evaluate_pose(project: dict[str, Any], frame: int) -> dict[str, Any]:
    skeleton = project["skeleton"]
    keyed_rotations = skeleton["rotation_keyframes"]
    local_rotations: dict[str, np.ndarray] = {}
    world_rotations: dict[str, np.ndarray] = {}
    world_positions: dict[str, np.ndarray] = {}
    rest_root_translation = np.asarray(skeleton["root_translation_keyframes"][0]["value"], dtype=np.float64)
    root_translation = root_translation_at(skeleton["root_translation_keyframes"], frame)

    for joint in topological_joints(skeleton):
        name = joint["name"]
        if name in keyed_rotations:
            local = rotation_at(keyed_rotations[name], frame)
        else:
            local = normalize(np.asarray(joint.get("rest_rotation", [1.0, 0.0, 0.0, 0.0]), dtype=np.float64))
        local_rotations[name] = local
        parent = joint.get("parent")
        if parent is None:
            world_rotations[name] = local
            world_positions[name] = root_translation + rotate_vector(local, np.asarray(joint["offset"], dtype=np.float64))
        else:
            world_rotations[name] = normalize(multiply(world_rotations[parent], local))
            world_positions[name] = world_positions[parent] + rotate_vector(
                world_rotations[parent],
                np.asarray(joint["offset"], dtype=np.float64),
            )

    hands = {}
    for arm_name in ("left", "right"):
        hand_joint = project["reach"][arm_name]["hand"]
        hands[arm_name] = world_positions[hand_joint]

    rotation_norm_error = max(
        abs(float(np.linalg.norm(quaternion)) - 1.0) for quaternion in world_rotations.values()
    )
    return {
        "frame": frame,
        "time_seconds": frame / float(project["fps"]),
        "root_translation": root_translation,
        "rest_root_translation": rest_root_translation,
        "local_rotations": local_rotations,
        "world_rotations": world_rotations,
        "world_positions": world_positions,
        "hands": hands,
        "max_rotation_norm_error": rotation_norm_error,
    }


def root_key_name(skeleton: dict[str, Any]) -> str:
    return skeleton["root"]


def evaluate_frames(project: dict[str, Any], frame_count: int) -> list[dict[str, Any]]:
    return [evaluate_pose(project, frame) for frame in range(frame_count)]

