"""Data structures shared by the generator, skinning and reporting layers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np


@dataclass
class Bone:
    name: str
    parent: str | None
    bind_local_translation: np.ndarray
    bind_local_rotation: np.ndarray
    length: float = 0.0
    label: str = ""

    def __post_init__(self) -> None:
        self.bind_local_translation = np.asarray(self.bind_local_translation, dtype=float).reshape(3)
        self.bind_local_rotation = np.asarray(self.bind_local_rotation, dtype=float).reshape(4)


@dataclass
class FramePose:
    """Absolute local joint pose for one frame.

    Entries not present in either mapping fall back to the bone's bind
    local transform.  Rotations are scalar-first quaternions.
    """

    index: int
    rotations: dict[str, np.ndarray] = field(default_factory=dict)
    translations: dict[str, np.ndarray] = field(default_factory=dict)
    label: str = ""
    twist_angle_deg: float = 0.0

    def copy(self) -> "FramePose":
        return FramePose(
            index=int(self.index),
            rotations={k: np.asarray(v, dtype=float).copy() for k, v in self.rotations.items()},
            translations={k: np.asarray(v, dtype=float).copy() for k, v in self.translations.items()},
            label=self.label,
            twist_angle_deg=float(self.twist_angle_deg),
        )


@dataclass
class Ring:
    index: int
    axis_position: float
    vertex_indices: list[int]
    segment: str
    center: np.ndarray


@dataclass
class RigidCase:
    name: str
    description: str
    bones: dict[str, Bone]
    vertices: np.ndarray
    normals: np.ndarray
    weights: list[list[tuple[str, float]]]
    inverse_bind: dict[str, np.ndarray]
    pose: FramePose
    expected_positions: np.ndarray
    expected_normals: np.ndarray
    tolerance: float = 1e-9


@dataclass
class PuppetSample:
    sample_id: str
    source_sample_id: str
    seed: int
    generator_version: str
    vertices: np.ndarray
    triangles: np.ndarray
    bind_normals: np.ndarray
    weights: list[list[tuple[str, float]]]
    bones: dict[str, Bone]
    inverse_bind: dict[str, np.ndarray]
    frames: list[FramePose]
    rings: list[Ring]
    segments: dict[str, list[int]]
    face_segments: list[str]
    joint_pairs: list[tuple[str, str]]
    twist_pair: tuple[str, str]
    twist_axis: np.ndarray
    removed_joints: dict[str, dict[str, Any]]
    rigid_cases: list[RigidCase]
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def vertex_count(self) -> int:
        return int(self.vertices.shape[0])

    @property
    def triangle_count(self) -> int:
        return int(self.triangles.shape[0])

    @property
    def bone_order(self) -> list[str]:
        return list(self.bones.keys())

    def frame(self, index: int) -> FramePose:
        return self.frames[int(index)]

    def bind_bbox(self) -> tuple[np.ndarray, np.ndarray]:
        return (
            np.min(self.vertices, axis=0),
            np.max(self.vertices, axis=0),
        )

    def vertex_weights(self, index: int) -> list[tuple[str, float]]:
        return list(self.weights[int(index)])

    def raw_weight_sum(self, index: int) -> float:
        return float(sum(float(w) for _, w in self.weights[int(index)]))


def serialize_pose(pose: FramePose) -> dict[str, Any]:
    return {
        "index": int(pose.index),
        "label": pose.label,
        "twist_angle_deg": float(pose.twist_angle_deg),
        "rotations": {
            k: [float(x) for x in np.asarray(v, dtype=float).reshape(4)]
            for k, v in pose.rotations.items()
        },
        "translations": {
            k: [float(x) for x in np.asarray(v, dtype=float).reshape(3)]
            for k, v in pose.translations.items()
        },
    }


def serializable(value: Any) -> Any:
    """Recursively convert NumPy containers to JSON-friendly Python values."""
    if isinstance(value, np.ndarray):
        return [serializable(x) for x in value.tolist()]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(k): serializable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [serializable(x) for x in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


__all__: Sequence[str] = (
    "Bone",
    "FramePose",
    "Ring",
    "RigidCase",
    "PuppetSample",
    "serialize_pose",
    "serializable",
)

