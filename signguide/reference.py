from __future__ import annotations

"""Small pure-Python quaternion/FK implementation used as an independent oracle.

It intentionally does not import :mod:`signguide.quaternion` or
:mod:`signguide.skeleton`, so an implementation mistake in the NumPy path is
unlikely to be copied into the oracle.
"""

import math
from bisect import bisect_right
from typing import Any


def _normalize(quaternion: list[float]) -> list[float]:
    norm = math.sqrt(sum(component * component for component in quaternion))
    if norm <= 1e-15:
        raise ValueError("zero quaternion")
    return [component / norm for component in quaternion]


def _multiply(left: list[float], right: list[float]) -> list[float]:
    lw, lx, ly, lz = left
    rw, rx, ry, rz = right
    return [
        lw * rw - lx * rx - ly * ry - lz * rz,
        lw * rx + lx * rw + ly * rz - lz * ry,
        lw * ry - lx * rz + ly * rw + lz * rx,
        lw * rz + lx * ry - ly * rx + lz * rw,
    ]


def _rotate(quaternion: list[float], vector: list[float]) -> list[float]:
    w, x, y, z = _normalize(quaternion)
    vx, vy, vz = vector
    tx = 2.0 * (y * vz - z * vy)
    ty = 2.0 * (z * vx - x * vz)
    tz = 2.0 * (x * vy - y * vx)
    return [
        vx + w * tx + (y * tz - z * ty),
        vy + w * ty + (z * tx - x * tz),
        vz + w * tz + (x * ty - y * tx),
    ]


def _slerp(left: list[float], right: list[float], amount: float) -> list[float]:
    q0 = _normalize(left)
    q1 = _normalize(right)
    dot = sum(a * b for a, b in zip(q0, q1))
    if dot < 0.0:
        q1 = [-component for component in q1]
        dot = -dot
    dot = min(1.0, max(-1.0, dot))
    if 1.0 - dot <= 1e-12:
        return _normalize([a + (b - a) * amount for a, b in zip(q0, q1)])
    theta = math.acos(dot)
    sine = math.sin(theta)
    left_weight = math.sin((1.0 - amount) * theta) / sine
    right_weight = math.sin(amount * theta) / sine
    return _normalize([left_weight * a + right_weight * b for a, b in zip(q0, q1)])


def _bracket(keyframes: list[dict[str, Any]], frame: int) -> tuple[dict[str, Any], dict[str, Any], float]:
    frames = [int(item["frame"]) for item in keyframes]
    if frame <= frames[0]:
        return keyframes[0], keyframes[0], 0.0
    if frame >= frames[-1]:
        return keyframes[-1], keyframes[-1], 0.0
    right_index = bisect_right(frames, frame)
    left = keyframes[right_index - 1]
    right = keyframes[right_index]
    amount = (frame - int(left["frame"])) / (int(right["frame"]) - int(left["frame"]))
    return left, right, amount


def _rotation_at(keyframes: list[dict[str, Any]], frame: int) -> list[float]:
    left, right, amount = _bracket(keyframes, frame)
    if left is right or amount <= 0.0:
        return _normalize(list(left["value"]))
    return _slerp(list(left["value"]), list(right["value"]), amount)


def _translation_at(keyframes: list[dict[str, Any]], frame: int) -> list[float]:
    left, right, amount = _bracket(keyframes, frame)
    start = [float(component) for component in left["value"]]
    end = [float(component) for component in right["value"]]
    if left is right or amount <= 0.0:
        return start
    return [a + (b - a) * amount for a, b in zip(start, end)]


def evaluate_frame(skeleton: dict[str, Any], frame: int) -> dict[str, Any]:
    by_name = {joint["name"]: joint for joint in skeleton["joints"]}
    local_rotations: dict[str, list[float]] = {}
    world_rotations: dict[str, list[float]] = {}
    world_positions: dict[str, list[float]] = {}
    root_translation = _translation_at(skeleton["root_translation_keyframes"], frame)

    def evaluate(name: str) -> None:
        if name in world_positions:
            return
        joint = by_name[name]
        local = _rotation_at(skeleton["rotation_keyframes"][name], frame)
        local_rotations[name] = local
        parent = joint.get("parent")
        offset = [float(component) for component in joint["offset"]]
        if parent is None:
            world_rotations[name] = local
            rotated = _rotate(local, offset)
            world_positions[name] = [root_translation[index] + rotated[index] for index in range(3)]
        else:
            evaluate(parent)
            world_rotations[name] = _normalize(_multiply(world_rotations[parent], local))
            rotated = _rotate(world_rotations[parent], offset)
            world_positions[name] = [
                world_positions[parent][index] + rotated[index] for index in range(3)
            ]

    for joint in skeleton["joints"]:
        evaluate(joint["name"])
    return {
        "frame": frame,
        "local_rotations": local_rotations,
        "world_rotations": world_rotations,
        "world_positions": world_positions,
    }


def evaluate_frames(skeleton: dict[str, Any], frame_count: int) -> list[dict[str, Any]]:
    return [evaluate_frame(skeleton, frame) for frame in range(frame_count)]


def compare_with_production(
    project: dict[str, Any],
    production_frames: list[dict[str, Any]],
    absolute_tolerance: float = 1e-10,
) -> dict[str, Any]:
    reference_frames = evaluate_frames(project["skeleton"], len(production_frames))
    max_rotation_error = 0.0
    max_world_rotation_error = 0.0
    max_position_error = 0.0
    first_mismatch: dict[str, Any] | None = None
    for frame, (production, reference) in enumerate(zip(production_frames, reference_frames)):
        production_local = production.get("local_rotations", production.get("joint_rotations"))
        production_world = production.get("world_rotations", production.get("joint_world_rotations"))
        production_positions = production.get("world_positions", production.get("joint_world_positions"))
        production_hands = production.get("hands")
        if production_local is None or production_world is None or production_positions is None or production_hands is None:
            raise ValueError("production frames must expose local rotations, world positions, and hands")
        for joint_name, expected in reference["local_rotations"].items():
            actual = production_local[joint_name]
            error = max(abs(float(actual[index]) - expected[index]) for index in range(4))
            max_rotation_error = max(max_rotation_error, error)
            if error > absolute_tolerance and first_mismatch is None:
                first_mismatch = {"frame": frame, "field": f"local_rotation.{joint_name}", "error": error}
        for joint_name, expected in reference["world_rotations"].items():
            actual = production_world[joint_name]
            error = max(abs(float(actual[index]) - expected[index]) for index in range(4))
            max_world_rotation_error = max(max_world_rotation_error, error)
            if error > absolute_tolerance and first_mismatch is None:
                first_mismatch = {"frame": frame, "field": f"world_rotation.{joint_name}", "error": error}
        for joint_name, expected in reference["world_positions"].items():
            actual = production_positions[joint_name]
            error = max(abs(float(actual[index]) - expected[index]) for index in range(3))
            max_position_error = max(max_position_error, error)
            if error > absolute_tolerance and first_mismatch is None:
                first_mismatch = {"frame": frame, "field": f"world_position.{joint_name}", "error": error}
        for hand_name, hand_joint in (
            ("left", project["reach"]["left"]["hand"]),
            ("right", project["reach"]["right"]["hand"]),
        ):
            expected = reference["world_positions"][hand_joint]
            actual = production_hands[hand_name]
            error = max(abs(float(actual[index]) - expected[index]) for index in range(3))
            max_position_error = max(max_position_error, error)
            if error > absolute_tolerance and first_mismatch is None:
                first_mismatch = {"frame": frame, "field": f"hand.{hand_name}", "error": error}
    return {
        "match": first_mismatch is None,
        "absolute_tolerance": absolute_tolerance,
        "max_rotation_error": max_rotation_error,
        "max_world_rotation_error": max_world_rotation_error,
        "max_hand_position_error": max_position_error,
        "first_mismatch": first_mismatch,
        "reference_frame_count": len(reference_frames),
    }

