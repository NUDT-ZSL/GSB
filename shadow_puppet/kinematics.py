from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .schema import ProjectionPlane, Scene


def rotation_z(angle: float) -> np.ndarray:
    cosine = float(np.cos(angle))
    sine = float(np.sin(angle))
    return np.array(
        [[cosine, -sine, 0.0], [sine, cosine, 0.0], [0.0, 0.0, 1.0]],
        dtype=float,
    )


@dataclass(frozen=True)
class FKResult:
    angles: dict[str, float]
    joint_positions: dict[str, np.ndarray]
    world_rotations: dict[str, np.ndarray]
    end_effector: np.ndarray
    end_effector_bone: str


def forward_kinematics(
    scene: Scene,
    angles: dict[str, float] | None = None,
    *,
    end_effector_bone: str | None = None,
) -> FKResult:
    """Evaluate the planar relative-angle chain with 3D-compatible vectors.

    Each child joint position is ``parent_position + parent_rotation @ offset``.
    The bone's own rotation is a local Z rotation relative to its parent.  The
    endpoint extends from the end-effector bone along ``tip_offset`` in that
    bone's local frame.
    """
    pose = dict(scene.initial_angles if angles is None else angles)
    missing = [name for name in scene.order if name not in pose]
    if missing:
        raise KeyError(f"missing angles for bones: {missing}")
    extra = sorted(set(pose) - set(scene.bones))
    if extra:
        raise KeyError(f"angles supplied for unknown bones: {extra}")

    positions: dict[str, np.ndarray] = {}
    rotations: dict[str, np.ndarray] = {}
    for name in scene.order:
        bone = scene.bones[name]
        local_rotation = rotation_z(float(pose[name]))
        if bone.parent is None:
            positions[name] = bone.offset.astype(float, copy=True)
            rotations[name] = local_rotation
        else:
            positions[name] = positions[bone.parent] + rotations[bone.parent] @ bone.offset
            rotations[name] = rotations[bone.parent] @ local_rotation

    selected_bone = end_effector_bone or scene.end_effector_bone
    if selected_bone not in scene.bones:
        raise KeyError(f"unknown end effector bone {selected_bone!r}")
    endpoint = positions[selected_bone] + rotations[selected_bone] @ scene.tip_offset

    return FKResult(
        angles={name: float(pose[name]) for name in scene.order},
        joint_positions=positions,
        world_rotations=rotations,
        end_effector=endpoint,
        end_effector_bone=selected_bone,
    )


def project_points(
    points: np.ndarray | list[np.ndarray],
    plane: ProjectionPlane,
) -> np.ndarray:
    """Orthographically project 3D world points onto the lamp-screen plane."""
    array = np.asarray(points, dtype=float)
    if array.shape[-1] == 2:
        array = np.concatenate([array, np.zeros((*array.shape[:-1], 1))], axis=-1)
    if array.shape[-1] != 3:
        raise ValueError("points must have two or three coordinates")
    relative = array - plane.origin
    return np.stack([relative @ plane.u, relative @ plane.v], axis=-1)


def plane_to_pixels(
    plane_points: np.ndarray,
    plane: ProjectionPlane,
) -> np.ndarray:
    """Map plane coordinates in ``[-width/2, width/2]`` to image pixels."""
    array = np.asarray(plane_points, dtype=float)
    width_px, height_px = plane.resolution
    x = (array[..., 0] + plane.width / 2.0) / plane.width * width_px
    y = (plane.height / 2.0 - array[..., 1]) / plane.height * height_px
    return np.stack([x, y], axis=-1)


def pixels_to_plane(
    pixel_points: np.ndarray,
    plane: ProjectionPlane,
) -> np.ndarray:
    """Inverse of :func:`plane_to_pixels`, using pixel centers as coordinates."""
    array = np.asarray(pixel_points, dtype=float)
    width_px, height_px = plane.resolution
    x = array[..., 0] / width_px * plane.width - plane.width / 2.0
    y = plane.height / 2.0 - array[..., 1] / height_px * plane.height
    return np.stack([x, y], axis=-1)


def distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.linalg.norm(np.asarray(a, dtype=float) - np.asarray(b, dtype=float)))


def wrap_angle(angle: float) -> float:
    return float((angle + np.pi) % (2.0 * np.pi) - np.pi)


def clamp_angle(angle: float, lower: float, upper: float) -> tuple[float, float]:
    if angle < lower:
        return lower, lower - angle
    if angle > upper:
        return upper, angle - upper
    return angle, 0.0
