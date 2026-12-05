"""Minimal rigid-body math for paper folding.

All folding joints are rotations about crease lines that live in the flat
net plane (``z = 0``).  Each joint is represented by a 4x4 homogeneous
transform mapping net-coordinate points into the frame after that joint.
Multiplying joint transforms along a root-to-facet chain gives the forward
kinematics of every facet.
"""

from __future__ import annotations

import numpy as np


def vec3(value) -> np.ndarray:
    arr = np.asarray(value, dtype=np.float64)
    if arr.shape != (3,):
        raise ValueError(f"expected a 3-vector, got shape {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"non-finite 3-vector: {value!r}")
    return arr


def unit_vector(value, *, name: str = "vector") -> np.ndarray:
    arr = vec3(value)
    norm = float(np.linalg.norm(arr))
    if not np.isfinite(norm) or norm < 1e-14:
        raise ValueError(f"{name} must be non-zero, got {value!r}")
    return arr / norm


def rodrigues_rotation(axis: np.ndarray, angle_rad: float) -> np.ndarray:
    """Return the 3x3 rotation matrix for a unit axis and angle (radians)."""
    u = unit_vector(axis, name="rotation axis")
    cos_a = float(np.cos(angle_rad))
    sin_a = float(np.sin(angle_rad))
    x, y, z = u
    one_minus_cos = 1.0 - cos_a
    return np.array(
        [
            [
                cos_a + x * x * one_minus_cos,
                x * y * one_minus_cos - z * sin_a,
                x * z * one_minus_cos + y * sin_a,
            ],
            [
                y * x * one_minus_cos + z * sin_a,
                cos_a + y * y * one_minus_cos,
                y * z * one_minus_cos - x * sin_a,
            ],
            [
                z * x * one_minus_cos - y * sin_a,
                z * y * one_minus_cos + x * sin_a,
                cos_a + z * z * one_minus_cos,
            ],
        ],
        dtype=np.float64,
    )


def rotation_about_line(
    line_point, axis_dir, angle_rad: float
) -> np.ndarray:
    """4x4 homogeneous transform rotating about the line through
    ``line_point`` with direction ``axis_dir`` by ``angle_rad``."""
    p0 = vec3(line_point)
    u = unit_vector(axis_dir, name="crease axis")
    rot3 = rodrigues_rotation(u, angle_rad)
    matrix = np.eye(4, dtype=np.float64)
    matrix[:3, :3] = rot3
    # x' = R x + (p0 - R p0)
    matrix[:3, 3] = p0 - rot3 @ p0
    return matrix


def identity_matrix() -> np.ndarray:
    return np.eye(4, dtype=np.float64)


def multiply(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return np.matmul(a, b)


def invert_rigid(matrix: np.ndarray) -> np.ndarray:
    """Invert a rigid 4x4 transform (rotation + translation)."""
    rot = matrix[:3, :3]
    translation = matrix[:3, 3]
    inverse = np.eye(4, dtype=np.float64)
    inverse[:3, :3] = rot.T
    inverse[:3, 3] = -rot.T @ translation
    return inverse


def apply_transform(matrix: np.ndarray, points) -> np.ndarray:
    """Apply a 4x4 transform to an (N, 3) array of points."""
    pts = np.asarray(points, dtype=np.float64)
    if pts.ndim == 1:
        pts = pts[None, :]
    if pts.shape[1] != 3:
        raise ValueError(f"expected (N,3) points, got {pts.shape}")
    homogeneous = np.concatenate(
        [pts, np.ones((pts.shape[0], 1), dtype=np.float64)], axis=1
    )
    transformed = homogeneous @ matrix.T
    return transformed[:, :3]


def distance(a, b) -> float:
    return float(np.linalg.norm(vec3(a) - vec3(b)))


def angle_deg_to_rad(deg: float) -> float:
    return float(deg) * np.pi / 180.0


def angle_rad_to_deg(rad: float) -> float:
    return float(rad) * 180.0 / np.pi


def clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))
