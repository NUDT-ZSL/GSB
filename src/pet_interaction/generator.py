from __future__ import annotations

import random
from collections.abc import Iterable
from typing import Any


PET_JOINTS = [
    "body_root",
    "tail_base",
    "neck",
    "head_center",
    "nose",
    "left_eye",
    "right_eye",
    "left_front_paw",
    "right_front_paw",
    "left_rear_paw",
    "right_rear_paw",
]

OWNER_JOINTS = [
    "body_root",
    "neck",
    "head",
    "left_shoulder",
    "right_shoulder",
    "left_hand",
    "right_hand",
    "left_foot",
    "right_foot",
]

VALID_ANOMALIES = {"unknown-prop", "missing-keypoint"}


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def _sub(left: tuple[float, float, float], right: tuple[float, float, float]) -> tuple[float, float, float]:
    return (left[0] - right[0], left[1] - right[1], left[2] - right[2])


def _add(left: tuple[float, float, float], right: tuple[float, float, float]) -> tuple[float, float, float]:
    return (left[0] + right[0], left[1] + right[1], left[2] + right[2])


def _mul(vector: tuple[float, float, float], scalar: float) -> tuple[float, float, float]:
    return (vector[0] * scalar, vector[1] * scalar, vector[2] * scalar)


def _norm(vector: tuple[float, float, float], fallback: tuple[float, float, float] = (0.0, 0.0, 1.0)):
    length = (vector[0] ** 2 + vector[1] ** 2 + vector[2] ** 2) ** 0.5
    if length < 1e-12:
        return fallback
    return (vector[0] / length, vector[1] / length, vector[2] / length)


def _cross(left: tuple[float, float, float], right: tuple[float, float, float]):
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def _piecewise(anchors: list[tuple[int, float]], frame: int) -> float:
    if frame <= anchors[0][0]:
        return anchors[0][1]
    for (start_frame, start_value), (end_frame, end_value) in zip(anchors, anchors[1:]):
        if start_frame <= frame <= end_frame:
            if end_frame == start_frame:
                return end_value
            ratio = (frame - start_frame) / (end_frame - start_frame)
            return start_value + (end_value - start_value) * ratio
    return anchors[-1][1]


def _joint_payload(
    xyz: tuple[float, float, float],
    focal_length: float,
    principal_x: float,
    principal_y: float,
) -> dict[str, float]:
    x, y, depth = xyz
    return {
        "u": _round(focal_length * x / depth + principal_x),
        "v": _round(focal_length * y / depth + principal_y),
        "depth": _round(depth),
    }


def _skeleton_frame(
    frame: int,
    timecode_ms: float,
    joints: dict[str, tuple[float, float, float]],
    focal_length: float,
    principal_x: float,
    principal_y: float,
) -> dict[str, Any]:
    return {
        "frame": frame,
        "timecode_ms": timecode_ms,
        "keypoints": {
            joint_name: _joint_payload(point, focal_length, principal_x, principal_y)
            for joint_name, point in joints.items()
        },
    }


def generate_project(
    seed: int = 20261129,
    frame_count: int = 150,
    fps: float = 30.0,
    anomalies: Iterable[str] = (),
) -> dict[str, Any]:
    """Create a deterministic teaching project.

    The fixed-seed stream only applies bounded visual jitter; interaction
    intent is explicit so the sample remains suitable for hand-checked
    acceptance values.
    """
    if frame_count < 120:
        raise ValueError("frame_count must be at least 120 for the teaching sample")
    if fps <= 0:
        raise ValueError("fps must be positive")
    anomaly_set = set(anomalies)
    unknown_anomalies = anomaly_set - VALID_ANOMALIES
    if unknown_anomalies:
        raise ValueError(f"unknown anomaly injection(s): {', '.join(sorted(unknown_anomalies))}")

    rng = random.Random(seed)
    focal_length = round(880.0 + rng.random() * 40.0, 6)
    principal_x = 640.0
    principal_y = 360.0

    def scale(base_frame: int) -> int:
        return min(frame_count - 1, max(0, int(round(base_frame * frame_count / 150.0))))

    world_z_offset = 3.0
    ball_center = (
        -0.62 + rng.uniform(-0.015, 0.015),
        1.00 + rng.uniform(-0.01, 0.01),
        world_z_offset + 2.15 + rng.uniform(-0.02, 0.02),
    )
    treat_center = (
        0.58 + rng.uniform(-0.015, 0.015),
        1.00 + rng.uniform(-0.01, 0.01),
        world_z_offset + 2.15 + rng.uniform(-0.02, 0.02),
    )
    props = {
        "ball_blue": {
            "min": [_round(ball_center[0] - 0.32), _round(ball_center[1] - 0.28), _round(ball_center[2] - 0.30)],
            "max": [_round(ball_center[0] + 0.32), _round(ball_center[1] + 0.28), _round(ball_center[2] + 0.30)],
        },
        "treat_pouch": {
            "min": [_round(treat_center[0] - 0.30), _round(treat_center[1] - 0.26), _round(treat_center[2] - 0.30)],
            "max": [_round(treat_center[0] + 0.30), _round(treat_center[1] + 0.26), _round(treat_center[2] + 0.30)],
        },
    }

    distance_anchors = [
        (scale(0), -0.62),
        (scale(9), -0.62),
        (scale(37), 0.00),
        (scale(38), 0.00),
        (scale(50), -0.30),
        (scale(59), -0.30),
        (scale(82), 0.10),
        (scale(88), 0.10),
        (scale(100), -0.25),
        (scale(104), -0.25),
        (scale(120), 0.05),
        (scale(149), 0.05),
    ]

    gaze_ranges = [
        (scale(15), scale(41), "ball_blue"),
        (scale(65), scale(91), "treat_pouch"),
        (scale(110), scale(149), "ball_blue"),
    ]

    def gaze_target(frame: int) -> tuple[str, tuple[float, float, float]] | None:
        for start, end, prop_id in gaze_ranges:
            if start <= frame <= end:
                return prop_id, ball_center if prop_id == "ball_blue" else treat_center
        return None

    owner_root = (0.92, 0.88, world_z_offset + 3.15)
    pet_frames: list[dict[str, Any]] = []
    owner_frames: list[dict[str, Any]] = []
    timecodes: list[float] = []

    for frame in range(frame_count):
        timecode = round(frame * 1000.0 / fps, 6)
        timecodes.append(timecode)
        pet_z = world_z_offset + _piecewise(distance_anchors, frame)
        root = (0.0, 0.43, pet_z)
        head_center = (0.0, 0.84, pet_z + 0.22)
        target = gaze_target(frame)
        if target is None:
            head_forward = _norm((0.0, 1.0, 0.35))
        else:
            head_forward = _norm(_sub(target[1], head_center))
        up = (0.0, 1.0, 0.0)
        side = _norm(_cross(head_forward, up), fallback=(1.0, 0.0, 0.0))
        nose = _add(head_center, _mul(head_forward, 0.16))
        left_eye = _add(_add(head_center, _mul(head_forward, 0.06)), _mul(side, 0.055))
        right_eye = _add(_add(head_center, _mul(head_forward, 0.06)), _mul(side, -0.055))
        pet_joints = {
            "body_root": root,
            "tail_base": (0.0, 0.43, pet_z - 0.34),
            "neck": (0.0, 0.66, pet_z + 0.13),
            "head_center": head_center,
            "nose": nose,
            "left_eye": left_eye,
            "right_eye": right_eye,
            "left_front_paw": (-0.13, 0.07, pet_z + 0.17),
            "right_front_paw": (0.13, 0.07, pet_z + 0.17),
            "left_rear_paw": (-0.15, 0.07, pet_z - 0.18),
            "right_rear_paw": (0.15, 0.07, pet_z - 0.18),
        }

        owner_joints = {
            "body_root": owner_root,
            "neck": (owner_root[0], 1.12, owner_root[2]),
            "head": (owner_root[0], 1.28, owner_root[2]),
            "left_shoulder": (owner_root[0] - 0.16, 1.09, owner_root[2]),
            "right_shoulder": (owner_root[0] + 0.16, 1.09, owner_root[2]),
            "left_hand": (owner_root[0] - 0.20, 0.98, owner_root[2] - 0.05),
            "right_hand": (owner_root[0] + 0.17, 1.02, owner_root[2] - 0.12),
            "left_foot": (owner_root[0] - 0.12, 0.08, owner_root[2] + 0.05),
            "right_foot": (owner_root[0] + 0.12, 0.08, owner_root[2] + 0.05),
        }
        active_gesture_prop = None
        if scale(10) <= frame <= scale(45) and not (scale(30) <= frame <= scale(34)):
            active_gesture_prop = "ball_blue"
        elif scale(30) <= frame <= scale(34):
            active_gesture_prop = "treat_pouch"
        elif scale(60) <= frame <= scale(96):
            active_gesture_prop = "treat_pouch"
        elif scale(105) <= frame <= scale(149):
            active_gesture_prop = "ball_blue"
        if active_gesture_prop is not None:
            target_center = ball_center if active_gesture_prop == "ball_blue" else treat_center
            shoulder = owner_joints["right_shoulder"]
            direction = _norm(_sub(target_center, shoulder))
            owner_joints["right_hand"] = _add(shoulder, _mul(direction, 0.45))

        pet_frames.append(
            _skeleton_frame(frame, timecode, pet_joints, focal_length, principal_x, principal_y)
        )
        owner_frames.append(
            _skeleton_frame(frame, timecode, owner_joints, focal_length, principal_x, principal_y)
        )

    events = [
        {
            "id": "gesture_ball_r1",
            "kind": "gesture",
            "prop_id": "ball_blue",
            "start_frame": scale(10),
            "end_frame": scale(45),
            "intensity": _round(0.74 + rng.random() * 0.04, 6),
        },
        {
            "id": "gesture_treat_probe",
            "kind": "gesture",
            "prop_id": "treat_pouch",
            "start_frame": scale(30),
            "end_frame": scale(34),
            "intensity": _round(0.93 + rng.random() * 0.04, 6),
        },
        {
            "id": "gesture_treat_r2",
            "kind": "gesture",
            "prop_id": "treat_pouch",
            "start_frame": scale(60),
            "end_frame": scale(96),
            "intensity": _round(0.82 + rng.random() * 0.04, 6),
        },
        {
            "id": "gesture_ball_r3",
            "kind": "gesture",
            "prop_id": "ball_blue",
            "start_frame": scale(105),
            "end_frame": scale(149),
            "intensity": _round(0.78 + rng.random() * 0.04, 6),
        },
        {
            "id": "snack_offer_r2",
            "kind": "snack_present",
            "prop_id": "treat_pouch",
            "start_frame": scale(55),
            "end_frame": scale(75),
            "intensity": _round(0.55 + rng.random() * 0.08, 6),
        },
        {
            "id": "lean_r1",
            "kind": "lean",
            "start_frame": scale(20),
            "end_frame": scale(42),
            "intensity": _round(0.35 + rng.random() * 0.10, 6),
        },
        {
            "id": "avoid_r2",
            "kind": "avoid",
            "start_frame": scale(86),
            "end_frame": scale(101),
            "intensity": _round(0.40 + rng.random() * 0.10, 6),
        },
    ]

    if "unknown-prop" in anomaly_set:
        for event in events:
            if event["id"] == "gesture_treat_probe":
                event["prop_id"] = "__missing_prop__"
                break
    if "missing-keypoint" in anomaly_set:
        target_frame = scale(40)
        pet_frames[target_frame]["keypoints"].pop("nose", None)

    project_id = f"pet-interaction-seed-{seed}"
    if anomaly_set:
        project_id += "-anomaly-" + "-".join(sorted(anomaly_set))

    return {
        "schema_version": "1.0",
        "project_id": project_id,
        "seed": int(seed),
        "video": {
            "fps": float(fps),
            "frame_count": frame_count,
            "timecodes_ms": timecodes,
        },
        "camera": {
            "focal_length_px": focal_length,
            "principal_point": [principal_x, principal_y],
        },
        "skeletons": {
            "pet": {
                "joint_names": PET_JOINTS,
                "frames": pet_frames,
            },
            "owner": {
                "joint_names": OWNER_JOINTS,
                "frames": owner_frames,
            },
        },
        "props": props,
        "events": events,
        "config": {
            "gaze": {
                "head_weight": 0.65,
                "body_weight": 0.35,
            },
            "turns": {
                "trend_window": 3,
                "response_deadline_frames": 15,
                "response_confirm_frames": 3,
                "end_confirm_frames": 1,
            },
            "summary": {
                "min_gaze_hold_ms": 600.0,
                "max_response_delay_ms": 250.0,
            },
        },
        "generation": {
            "seed": int(seed),
            "frame_count": frame_count,
            "fps": float(fps),
            "anomalies": sorted(anomaly_set),
        },
    }

