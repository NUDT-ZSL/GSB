"""Vectorized 3D camera and light-space geometry helpers."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


UP = np.array([0.0, 1.0, 0.0], dtype=np.float64)


def normalize(vector: np.ndarray | tuple[float, ...], eps: float = 1e-12) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float64)
    length = float(np.linalg.norm(array))
    if length < eps:
        raise ValueError("Cannot normalize a near-zero vector")
    return array / length


@dataclass
class Basis:
    eye: np.ndarray
    right: np.ndarray
    up: np.ndarray
    forward: np.ndarray
    label: str = "camera"

    def coordinates(self, points: np.ndarray) -> np.ndarray:
        """Return x=right, y=up, depth=forward coordinates. Depth is positive."""
        points_array = np.asarray(points, dtype=np.float64)
        relative = points_array - self.eye
        return np.stack(
            (
                relative @ self.right,
                relative @ self.up,
                relative @ self.forward,
            ),
            axis=-1,
        )


def look_at(eye: np.ndarray | tuple[float, float, float],
            target: np.ndarray | tuple[float, float, float],
            up: np.ndarray | tuple[float, float, float] = UP,
            label: str = "camera") -> Basis:
    eye_array = np.asarray(eye, dtype=np.float64)
    target_array = np.asarray(target, dtype=np.float64)
    up_array = np.asarray(up, dtype=np.float64)
    forward = normalize(target_array - eye_array)
    if abs(float(np.dot(forward, normalize(up_array)))) > 0.999:
        up_array = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    right = normalize(np.cross(forward, up_array))
    camera_up = np.cross(right, forward)
    return Basis(eye=eye_array, right=right, up=camera_up, forward=forward, label=label)


def focal_pixels(height: int, fov_y_deg: float) -> float:
    return float(height) / (2.0 * np.tan(np.radians(fov_y_deg) / 2.0))


def project_perspective(coords: np.ndarray, width: int, height: int, fov_y_deg: float) -> np.ndarray:
    """Project camera coordinates to pixel x, pixel y (top origin), depth."""
    coords_array = np.asarray(coords, dtype=np.float64)
    x = coords_array[..., 0]
    y = coords_array[..., 1]
    depth = coords_array[..., 2]
    focal = focal_pixels(height, fov_y_deg)
    safe_depth = np.where(depth > 1e-6, depth, 1e-6)
    pixel_x = width / 2.0 + x * focal / safe_depth
    pixel_y = height / 2.0 - y * focal / safe_depth
    return np.stack((pixel_x, pixel_y, depth), axis=-1)


def world_from_pixel(pixel_x: np.ndarray, pixel_y: np.ndarray, depth: np.ndarray,
                     basis: Basis, width: int, height: int, fov_y_deg: float) -> np.ndarray:
    focal = focal_pixels(height, fov_y_deg)
    camera_x = (np.asarray(pixel_x, dtype=np.float64) - width / 2.0) * depth / focal
    camera_y = (height / 2.0 - np.asarray(pixel_y, dtype=np.float64)) * depth / focal
    world = (
        basis.eye[None, :]
        + camera_x[..., None] * basis.right[None, :]
        + camera_y[..., None] * basis.up[None, :]
        + depth[..., None] * basis.forward[None, :]
    )
    return world


def frustum_slice_corners(basis: Basis, depth_near: float, depth_far: float,
                          fov_y_deg: float, aspect: float) -> np.ndarray:
    tan_half_y = float(np.tan(np.radians(fov_y_deg) / 2.0))
    corners = []
    for depth in (depth_near, depth_far):
        half_y = depth * tan_half_y
        half_x = half_y * aspect
        center = basis.eye + basis.forward * depth
        for sx in (-1.0, 1.0):
            for sy in (-1.0, 1.0):
                corners.append(center + basis.right * (sx * half_x) + basis.up * (sy * half_y))
    return np.asarray(corners, dtype=np.float64)


def square_ortho_bounds(x_values: np.ndarray, y_values: np.ndarray,
                        margin: float = 0.0) -> tuple[float, float, float, float, float]:
    x_min = float(np.min(x_values)) - margin
    x_max = float(np.max(x_values)) + margin
    y_min = float(np.min(y_values)) - margin
    y_max = float(np.max(y_values)) + margin
    side = max(x_max - x_min, y_max - y_min)
    center_x = (x_min + x_max) / 2.0
    center_y = (y_min + y_max) / 2.0
    return center_x - side / 2.0, center_x + side / 2.0, center_y - side / 2.0, center_y + side / 2.0, side


def face_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    normals = np.cross(v1 - v0, v2 - v0)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = normals / np.maximum(lengths, 1e-12)
    return normals.astype(np.float64)


def transform_points(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    homogeneous = np.concatenate(
        [np.asarray(points, dtype=np.float64), np.ones((len(points), 1), dtype=np.float64)],
        axis=1,
    )
    return (homogeneous @ np.asarray(matrix, dtype=np.float64).T)[..., :3]
