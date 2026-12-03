"""Condition-to-pose driving and pose envelope measurements."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .rig import Joint


DEFAULT_DRIVE = {
    "jaw_base": 2.5,
    "jaw_laugh_gain": 30.0,
    "jaw_intensity_gain": 3.2,
    "jaw_oscillation": 0.75,
    "chin_base": 1.0,
    "chin_laugh_gain": 8.0,
    "corner_base": 0.0,
    "corner_gain": 19.0,
    "corner_intensity_gain": 1.4,
    "corner_oscillation": 0.8,
    "brow_gain": 9.0,
    "brow_oscillation": 1.0,
    "head_gain": 2.8,
}


def smooth_envelope(values: np.ndarray, radius: int = 2) -> np.ndarray:
    if radius <= 0:
        return np.asarray(values, dtype=np.float64).copy()
    values = np.asarray(values, dtype=np.float64)
    prefix = np.concatenate([[0.0], np.cumsum(values, dtype=np.float64)])
    output = np.empty_like(values)
    for index in range(len(values)):
        low = max(0, index - radius)
        high = min(len(values), index + radius + 1)
        output[index] = (prefix[high] - prefix[low]) / float(high - low)
    return output


def _condition(condition_names: list[str], frame: int, conditions: np.ndarray, name: str) -> float:
    try:
        index = condition_names.index(name)
    except ValueError:
        return 0.0
    return float(conditions[frame, index])


def drive_pose(
    conditions: np.ndarray,
    condition_names: list[str],
    joint_names: list[str],
    *,
    drive_parameters: dict[str, Any] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    parameters = dict(DEFAULT_DRIVE)
    if drive_parameters:
        parameters.update(drive_parameters)
    frame_count = len(conditions)
    joint_index = {name: index for index, name in enumerate(joint_names)}
    rotations = np.zeros((frame_count, len(joint_names), 3), dtype=np.float64)
    root_translation = np.zeros((frame_count, 3), dtype=np.float64)

    combined_energy = smooth_envelope(
        np.asarray(
            [_condition(condition_names, i, conditions, "combined_energy") for i in range(frame_count)]
        )
    )
    f0_norm = smooth_envelope(
        np.asarray([_condition(condition_names, i, conditions, "f0_norm") for i in range(frame_count)])
    )
    intensity = smooth_envelope(
        np.asarray([_condition(condition_names, i, conditions, "intensity") for i in range(frame_count)])
    )
    arousal = smooth_envelope(
        np.asarray([_condition(condition_names, i, conditions, "arousal") for i in range(frame_count)])
    )
    valence = smooth_envelope(
        np.asarray([_condition(condition_names, i, conditions, "valence") for i in range(frame_count)])
    )
    dialogue = smooth_envelope(
        np.asarray(
            [_condition(condition_names, i, conditions, "track:dialogue") for i in range(frame_count)]
        )
    )
    laugh = smooth_envelope(
        np.asarray([_condition(condition_names, i, conditions, "track:laugh") for i in range(frame_count)])
    )
    if float(np.max(laugh)) < 1e-9:
        laugh = combined_energy

    for frame in range(frame_count):
        smile_signal = float(
            np.clip(0.53 * laugh[frame] + 0.39 * intensity[frame] + 0.08 * arousal[frame], 0.0, 1.0)
        )
        speech_signal = float(np.clip(0.72 * dialogue[frame] + 0.28 * f0_norm[frame], 0.0, 1.0))
        jaw = (
            float(parameters["jaw_base"])
            + float(parameters["jaw_laugh_gain"]) * laugh[frame]
            + float(parameters["jaw_intensity_gain"]) * intensity[frame]
            + float(parameters["jaw_oscillation"])
            * math.sin(frame * 0.37)
            * laugh[frame]
        )
        chin = (
            float(parameters["chin_base"])
            + float(parameters["chin_laugh_gain"]) * smile_signal
            + 0.8 * math.sin(frame * 0.31 + 0.8) * laugh[frame]
        )
        corner = (
            float(parameters["corner_base"])
            + float(parameters["corner_gain"]) * smile_signal
            + float(parameters["corner_intensity_gain"]) * intensity[frame]
            + float(parameters["corner_oscillation"])
            * math.sin(frame * 0.43 + 0.4)
            * laugh[frame]
        )
        brow = (
            float(parameters["brow_gain"]) * smile_signal
            + float(parameters["brow_oscillation"]) * math.sin(frame * 0.29)
            * (0.35 + 0.65 * arousal[frame])
            + 0.8 * valence[frame]
        )
        head_z = (
            float(parameters["head_gain"]) * laugh[frame] * math.sin(frame * 0.17 + 0.2)
            + 0.8 * speech_signal
        )
        head_x = 0.6 * math.sin(frame * 0.21) * valence[frame]
        head_y = 0.5 * math.sin(frame * 0.19 + 0.5) * speech_signal
        if "jaw" in joint_index:
            rotations[frame, joint_index["jaw"], 0] = jaw
        if "chin" in joint_index:
            rotations[frame, joint_index["chin"], 0] = chin
        if "corner_L" in joint_index:
            rotations[frame, joint_index["corner_L"], 1] = corner
        if "corner_R" in joint_index:
            rotations[frame, joint_index["corner_R"], 1] = -corner
        if "brow_L" in joint_index:
            rotations[frame, joint_index["brow_L"], 0] = brow
        if "brow_R" in joint_index:
            rotations[frame, joint_index["brow_R"], 0] = brow * 0.94
        if "head" in joint_index:
            rotations[frame, joint_index["head"], 0] = head_x
            rotations[frame, joint_index["head"], 1] = head_y
            rotations[frame, joint_index["head"], 2] = head_z
        root_translation[frame] = [
            0.0015 * math.sin(frame * 0.13) * smile_signal,
            0.0020 * math.sin(frame * 0.23 + 1.1) * laugh[frame],
            0.0,
        ]

    return rotations, root_translation


DYNAMIC_AXES: dict[str, tuple[str, ...]] = {
    "jaw": ("x",),
    "chin": ("x",),
    "corner_L": ("y",),
    "corner_R": ("y",),
    "brow_L": ("x",),
    "brow_R": ("x",),
    "head": ("x", "y", "z"),
}


def pose_envelope(
    curves: np.ndarray,
    joint_names: list[str],
    constraints: Any | None = None,
) -> np.ndarray:
    """Return a normalized intensity envelope from key facial channels.

    The envelope is a weighted average of jaw, mouth-corner, brow, chin and
    head activation relative to their legal ranges. It is clipped to [0, 1]
    so an intentionally over-driven raw pose saturates rather than producing
    an unconstrained score.
    """
    index = {name: i for i, name in enumerate(joint_names)}
    jaw_limit = 28.0
    corner_limit = 12.0
    brow_limit = 14.0
    chin_limit = 12.0
    head_limit = 6.0
    if constraints is not None:
        if "jaw" in constraints.joint_limits:
            jaw_limit = max(constraints.joint_limits["jaw"]["x"][1], 1e-6)
        if "corner_L" in constraints.joint_limits:
            corner_limit = max(constraints.joint_limits["corner_L"]["y"][1], 1e-6)
        if "brow_L" in constraints.joint_limits:
            brow_limit = max(constraints.joint_limits["brow_L"]["x"][1], 1e-6)
        if "chin" in constraints.joint_limits:
            chin_limit = max(constraints.joint_limits["chin"]["x"][1], 1e-6)
        if "head" in constraints.joint_limits:
            head_limit = max(
                constraints.joint_limits["head"]["x"][1],
                constraints.joint_limits["head"]["y"][1],
                constraints.joint_limits["head"]["z"][1],
                1e-6,
            )

    jaw = np.zeros(len(curves), dtype=np.float64)
    corner = np.zeros(len(curves), dtype=np.float64)
    brow = np.zeros(len(curves), dtype=np.float64)
    chin = np.zeros(len(curves), dtype=np.float64)
    head = np.zeros(len(curves), dtype=np.float64)
    if "jaw" in index:
        jaw = np.clip(np.abs(curves[:, index["jaw"], 0]) / jaw_limit, 0.0, 1.0)
    if "corner_L" in index and "corner_R" in index:
        corner = 0.5 * (
            np.clip(np.abs(curves[:, index["corner_L"], 1]) / corner_limit, 0.0, 1.0)
            + np.clip(np.abs(curves[:, index["corner_R"], 1]) / corner_limit, 0.0, 1.0)
        )
    if "brow_L" in index and "brow_R" in index:
        brow = 0.5 * (
            np.clip(np.abs(curves[:, index["brow_L"], 0]) / brow_limit, 0.0, 1.0)
            + np.clip(np.abs(curves[:, index["brow_R"], 0]) / brow_limit, 0.0, 1.0)
        )
    if "chin" in index:
        chin = np.clip(np.abs(curves[:, index["chin"], 0]) / chin_limit, 0.0, 1.0)
    if "head" in index:
        head = np.mean(
            [
                np.clip(np.abs(curves[:, index["head"], axis]) / head_limit, 0.0, 1.0)
                for axis in range(3)
            ],
            axis=0,
        )
    envelope = 0.32 * jaw + 0.28 * corner + 0.18 * brow + 0.12 * chin + 0.10 * head
    return np.clip(envelope, 0.0, 1.0)


def smooth_curves(curves: np.ndarray, radius: int = 1) -> np.ndarray:
    if radius <= 0 or len(curves) < 3:
        return np.asarray(curves, dtype=np.float64).copy()
    result = np.asarray(curves, dtype=np.float64).copy()
    for frame in range(len(curves)):
        low = max(0, frame - radius)
        high = min(len(curves), frame + radius + 1)
        result[frame] = np.mean(curves[low:high], axis=0)
    return result
