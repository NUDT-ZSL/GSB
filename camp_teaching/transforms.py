from __future__ import annotations

import math
from typing import Any

import numpy as np


def _rotation_x(angle: float) -> np.ndarray:
    cosine, sine = math.cos(angle), math.sin(angle)
    return np.array(
        [[1.0, 0.0, 0.0], [0.0, cosine, -sine], [0.0, sine, cosine]],
        dtype=np.float64,
    )


def _rotation_y(angle: float) -> np.ndarray:
    cosine, sine = math.cos(angle), math.sin(angle)
    return np.array(
        [[cosine, 0.0, sine], [0.0, 1.0, 0.0], [-sine, 0.0, cosine]],
        dtype=np.float64,
    )


def _rotation_z(angle: float) -> np.ndarray:
    cosine, sine = math.cos(angle), math.sin(angle)
    return np.array(
        [[cosine, -sine, 0.0], [sine, cosine, 0.0], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )


def pose_matrix(pose: dict[str, Any] | None) -> np.ndarray:
    matrix = np.eye(4, dtype=np.float64)
    if not pose:
        return matrix
    position = np.asarray(pose.get("position", [0.0, 0.0, 0.0]), dtype=np.float64)
    rotation = np.asarray(pose.get("rotation_deg", [0.0, 0.0, 0.0]), dtype=np.float64)
    rx, ry, rz = np.deg2rad(rotation)
    matrix[:3, :3] = _rotation_z(rz) @ _rotation_y(ry) @ _rotation_x(rx)
    matrix[:3, 3] = position
    return matrix


def transform_points(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    homogeneous = np.concatenate(
        [points, np.ones((points.shape[0], 1), dtype=np.float64)], axis=1
    )
    return (homogeneous @ matrix.T)[:, :3]


def transform_point(point: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    homogeneous = np.append(point, 1.0)
    return (matrix @ homogeneous)[:3]
