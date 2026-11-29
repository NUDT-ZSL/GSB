from __future__ import annotations

import random
from typing import Any

from .quaternion import axis_angle, multiply, normalize


def _quat_list(*quaternions):
    result = quaternions[0]
    for quaternion in quaternions[1:]:
        result = multiply(result, quaternion)
    return [round(float(component), 12) for component in normalize(result)]


def _rotation_keys(frames: list[tuple[int, list[float]]]) -> list[dict[str, Any]]:
    return [{"frame": frame, "value": value} for frame, value in frames]


def _duration_frames(translation: str, rhythm_weight: float, settings: dict[str, Any]) -> int:
    import math

    chars = sum(1 for char in translation if not char.isspace())
    seconds = chars / float(settings["chars_per_second"]) * rhythm_weight
    return max(int(settings["min_sentence_frames"]), math.ceil(seconds * float(settings["fps"])))


def generate_project(seed: int = 20261130, version: int = 1) -> dict[str, Any]:
    """Build the fixed-seed municipal-hall demo project.

    The seed controls small, reproducible posture offsets. Sentence durations
    remain a pure function of translation length, rhythm weight, FPS and the
    declared minimum.
    """

    rng = random.Random(seed)
    timing = {
        "chars_per_second": 7.5,
        "min_sentence_frames": 24,
        "default_transition_frames": 6,
    }
    fps = 30
    sentence_specs = [
        {
            "id": "S1",
            "translation": "您好，欢迎来到市公共服务大厅。",
            "rhythm_weight": 1.0,
            "subtitle": {"event_id": "SUB-S1", "text": "您好，欢迎来到市公共服务大厅。", "anchor": [0.08, 0.62]},
            "transition_after": {"frames": 7},
        },
        {
            "id": "S2",
            "translation": "请取号后到右侧等候区就座。",
            "rhythm_weight": 1.12,
            "subtitle": {"event_id": "SUB-S2", "text": "请取号后到右侧等候区就座。", "anchor": [0.10, 0.63]},
            "transition_after": {"frames": 6},
        },
        {
            "id": "S3",
            "translation": "展板上有无障碍设施分布图。",
            "rhythm_weight": 0.94,
            "subtitle": {"event_id": "SUB-S3", "text": "展板上有无障碍设施分布图。", "anchor": [0.09, 0.60]},
            "transition_after": {"frames": 5},
        },
        {
            "id": "S4",
            "translation": "需要帮助请按服务台呼叫按钮。",
            "rhythm_weight": 1.06,
            "subtitle": {"event_id": "SUB-S4", "text": "需要帮助请按服务台呼叫按钮。", "anchor": [0.11, 0.64]},
            "transition_after": {"frames": 6},
        },
        {
            "id": "S5",
            "translation": "感谢您的配合，祝您办事顺利。",
            "rhythm_weight": 1.0,
            "subtitle": {"event_id": "SUB-S5", "text": "感谢您的配合，祝您办事顺利。", "anchor": [0.08, 0.61]},
            "transition_after": {"frames": 0},
        },
    ]

    project: dict[str, Any] = {
        "schema": "signguide.project.v1",
        "project_id": "municipal-hall-guide",
        "version": version,
        "seed": seed,
        "fps": fps,
        "timing": timing,
        "race_policy": {
            "winner": "hotspot",
            "declaration": "hotspot owns every contested integer frame; subtitle ranges contract inside their declared anchor and may split or become suppressed",
        },
        "sentences": sentence_specs,
        "hotspots": [
            {
                "id": "H1",
                "sentence_id": "S1",
                "label": "总服务台",
                "anchor": [0.60, 0.94],
                "polygon": [[0.07, 0.60], [0.30, 0.60], [0.30, 0.88], [0.07, 0.88]],
                "jump_to": "S3",
                "race_priority": 20,
            },
            {
                "id": "H2",
                "sentence_id": "S2",
                "label": "右侧等候区",
                "anchor": [0.68, 0.95],
                "polygon": [[0.38, 0.52], [0.62, 0.52], [0.62, 0.80], [0.38, 0.80]],
                "jump_to": "S4",
                "race_priority": 10,
            },
            {
                "id": "H3",
                "sentence_id": "S3",
                "label": "无障碍设施展板",
                "anchor": [0.56, 0.91],
                "polygon": [[0.69, 0.50], [0.93, 0.50], [0.93, 0.83], [0.69, 0.83]],
                "jump_to": "S1",
                "race_priority": 30,
            },
            {
                "id": "H4",
                "sentence_id": "S4",
                "label": "呼叫按钮",
                "anchor": [0.62, 0.93],
                "polygon": [[0.12, 0.20], [0.31, 0.20], [0.31, 0.42], [0.12, 0.42]],
                "jump_to": "S5",
                "race_priority": 15,
            },
        ],
        "hand_radius": 0.072,
    }

    durations = [
        _duration_frames(sentence["translation"], sentence["rhythm_weight"], {**timing, "fps": fps})
        for sentence in project["sentences"]
    ]
    total_frames = sum(durations)
    total_frames += sum(
        int(sentence.get("transition_after", {}).get("frames", timing["default_transition_frames"]))
        for sentence in project["sentences"]
    )
    total_frames -= 1
    last = max(1, total_frames)

    root_keys = [
        (0, [0.0, 0.0, 0.0]),
        (int(0.18 * last), [0.025, 0.0, 0.01]),
        (int(0.36 * last), [0.135, 0.0, 0.0]),
        (int(0.50 * last), [0.145, 0.0, 0.0]),
        (int(0.64 * last), [0.02, 0.0, 0.0]),
        (int(0.82 * last), [0.0, 0.0, 0.0]),
        (last, [0.0, 0.0, 0.0]),
    ]
    root_keys = _dedupe_frames(root_keys)

    joints = [
        {"name": "pelvis", "parent": None, "offset": [0.0, 0.0, 0.0]},
        {"name": "spine", "parent": "pelvis", "offset": [0.0, 0.24, 0.0]},
        {"name": "chest", "parent": "spine", "offset": [0.0, 0.12, 0.0]},
        {"name": "neck", "parent": "chest", "offset": [0.0, 0.14, 0.0]},
        {"name": "head", "parent": "neck", "offset": [0.0, 0.11, 0.0]},
        {"name": "left_shoulder", "parent": "chest", "offset": [0.26, 0.03, 0.0]},
        {"name": "left_elbow", "parent": "left_shoulder", "offset": [0.0, -0.28, 0.0]},
        {"name": "left_wrist", "parent": "left_elbow", "offset": [0.0, -0.26, 0.0]},
        {"name": "left_hand", "parent": "left_wrist", "offset": [0.0, -0.06, 0.0]},
        {"name": "right_shoulder", "parent": "chest", "offset": [-0.26, 0.03, 0.0]},
        {"name": "right_elbow", "parent": "right_shoulder", "offset": [0.0, -0.28, 0.0]},
        {"name": "right_wrist", "parent": "right_elbow", "offset": [0.0, -0.26, 0.0]},
        {"name": "right_hand", "parent": "right_wrist", "offset": [0.0, -0.06, 0.0]},
    ]
    rotations: dict[str, list[dict[str, Any]]] = {}

    body_frames = [0, int(0.20 * last), int(0.40 * last), int(0.60 * last), int(0.78 * last), last]
    body_frames = sorted(set(body_frames))
    for joint_name in ("spine", "chest", "neck", "head"):
        keys = []
        for frame in body_frames:
            angle = rng.uniform(-3.5, 3.5)
            keys.append((frame, [round(float(component), 12) for component in axis_angle("z", angle)]))
        rotations[joint_name] = _rotation_keys(keys)

    left_shoulder_frames = [
        (0, _quat_list(axis_angle("z", 4))),
        (int(0.16 * last), _quat_list(axis_angle("x", -25), axis_angle("z", -12))),
        (int(0.39 * last), _quat_list(axis_angle("x", -88), axis_angle("z", -3))),
        (int(0.49 * last), _quat_list(axis_angle("x", -92), axis_angle("z", 2))),
        (int(0.60 * last), _quat_list(axis_angle("x", -18), axis_angle("z", -20))),
        (int(0.75 * last), _quat_list(axis_angle("x", -58), axis_angle("y", 8))),
        (last, _quat_list(axis_angle("z", 4))),
    ]
    rotations["left_shoulder"] = _rotation_keys(_dedupe_quat_frames(left_shoulder_frames))
    rotations["left_elbow"] = _rotation_keys(
        _dedupe_quat_frames(
            [
                (0, _quat_list(axis_angle("x", 70))),
                (int(0.16 * last), _quat_list(axis_angle("x", 82))),
                (int(0.39 * last), _quat_list(axis_angle("x", 70))),
                (int(0.49 * last), _quat_list(axis_angle("x", 72))),
                (int(0.60 * last), _quat_list(axis_angle("x", 2))),
                (int(0.75 * last), _quat_list(axis_angle("x", 64))),
                (last, _quat_list(axis_angle("x", 70))),
            ]
        )
    )
    rotations["left_wrist"] = _rotation_keys(
        _dedupe_quat_frames(
            [
                (0, [1.0, 0.0, 0.0, 0.0]),
                (int(0.30 * last), _quat_list(axis_angle("y", 18))),
                (int(0.54 * last), _quat_list(axis_angle("y", -22))),
                (last, [1.0, 0.0, 0.0, 0.0]),
            ]
        )
    )
    rotations["left_hand"] = _rotation_keys(
        _dedupe_quat_frames(
            [
                (0, [1.0, 0.0, 0.0, 0.0]),
                (int(0.42 * last), _quat_list(axis_angle("x", 20))),
                (int(0.71 * last), _quat_list(axis_angle("x", -18))),
                (last, [1.0, 0.0, 0.0, 0.0]),
            ]
        )
    )

    right_shoulder_frames = [
        (0, _quat_list(axis_angle("z", -4))),
        (int(0.12 * last), _quat_list(axis_angle("x", -16), axis_angle("z", 16))),
        (int(0.38 * last), _quat_list(axis_angle("x", -89), axis_angle("z", 4))),
        (int(0.48 * last), _quat_list(axis_angle("x", -91), axis_angle("z", 0))),
        (int(0.62 * last), _quat_list(axis_angle("x", -8), axis_angle("z", 28))),
        (int(0.80 * last), _quat_list(axis_angle("x", -50), axis_angle("y", -10))),
        (last, _quat_list(axis_angle("z", -4))),
    ]
    rotations["right_shoulder"] = _rotation_keys(_dedupe_quat_frames(right_shoulder_frames))
    rotations["right_elbow"] = _rotation_keys(
        _dedupe_quat_frames(
            [
                (0, _quat_list(axis_angle("x", 68))),
                (int(0.12 * last), _quat_list(axis_angle("x", 75))),
                (int(0.38 * last), _quat_list(axis_angle("x", 68))),
                (int(0.48 * last), _quat_list(axis_angle("x", 74))),
                (int(0.62 * last), _quat_list(axis_angle("x", 8))),
                (int(0.80 * last), _quat_list(axis_angle("x", 72))),
                (last, _quat_list(axis_angle("x", 68))),
            ]
        )
    )
    rotations["right_wrist"] = _rotation_keys(
        _dedupe_quat_frames(
            [
                (0, [1.0, 0.0, 0.0, 0.0]),
                (int(0.26 * last), _quat_list(axis_angle("y", -16))),
                (int(0.58 * last), _quat_list(axis_angle("y", 20))),
                (last, [1.0, 0.0, 0.0, 0.0]),
            ]
        )
    )
    rotations["right_hand"] = _rotation_keys(
        _dedupe_quat_frames(
            [
                (0, [1.0, 0.0, 0.0, 0.0]),
                (int(0.44 * last), _quat_list(axis_angle("x", -18))),
                (int(0.73 * last), _quat_list(axis_angle("x", 16))),
                (last, [1.0, 0.0, 0.0, 0.0]),
            ]
        )
    )
    rotations["pelvis"] = _rotation_keys(
        _dedupe_quat_frames(
            [
                (0, [1.0, 0.0, 0.0, 0.0]),
                (int(0.36 * last), _quat_list(axis_angle("z", 2.5))),
                (int(0.64 * last), _quat_list(axis_angle("z", -2.0))),
                (last, [1.0, 0.0, 0.0, 0.0]),
            ]
        )
    )

    project["skeleton"] = {
        "root": "pelvis",
        "joints": joints,
        "root_translation_keyframes": [{"frame": frame, "value": value} for frame, value in root_keys],
        "rotation_keyframes": {name: rotations[name] for name in (joint["name"] for joint in joints)},
    }
    project["reach"] = {
        "root_limit": 0.10,
        "root_origin": [0.0, 0.0, 0.0],
        "left": {
            "shoulder": "left_shoulder",
            "elbow": "left_elbow",
            "hand": "left_hand",
            "radius": 0.50,
            "forearm_limit": 0.32,
        },
        "right": {
            "shoulder": "right_shoulder",
            "elbow": "right_elbow",
            "hand": "right_hand",
            "radius": 0.50,
            "forearm_limit": 0.32,
        },
    }
    project["colliders"] = [
        {
            "id": "torso",
            "kind": "torso",
            "owner": "pelvis",
            "local_center": [0.0, 0.22, 0.0],
            "half_extents": [0.17, 0.21, 0.11],
            "orientation": [1.0, 0.0, 0.0, 0.0],
        },
        {
            "id": "wayfinding-board",
            "kind": "board",
            "owner": "world",
            "local_center": [0.0, 0.22, 0.31],
            "half_extents": [0.55, 0.28, 0.045],
            "orientation": [1.0, 0.0, 0.0, 0.0],
        },
    ]
    return project


def _dedupe_frames(items: list[tuple[int, list[float]]]) -> list[tuple[int, list[float]]]:
    by_frame: dict[int, list[float]] = {}
    for frame, value in items:
        by_frame[frame] = value
    return sorted(by_frame.items())


def _dedupe_quat_frames(items: list[tuple[int, list[float]]]) -> list[tuple[int, list[float]]]:
    return _dedupe_frames(items)

