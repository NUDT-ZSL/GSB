"""Deterministic mirror geometry, camera rays, and normal interpolation."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

import numpy as np


@dataclass(frozen=True)
class CameraView:
    view_id: str
    position: tuple[float, float, float]
    target: tuple[float, float, float]
    up: tuple[float, float, float]
    tan_half_angle: float
    width: int
    height: int

    @property
    def resolution(self) -> tuple[int, int]:
        return self.height, self.width

    def as_dict(self) -> dict[str, Any]:
        return {
            "view_id": self.view_id,
            "position": list(self.position),
            "target": list(self.target),
            "up": list(self.up),
            "tan_half_angle": self.tan_half_angle,
            "width": self.width,
            "height": self.height,
        }


def base_height(x: np.ndarray | float, y: np.ndarray | float) -> np.ndarray | float:
    """Smooth concave non-spherical test surface."""

    return -0.16 * (x * x + y * y) + 0.015 * (x**4 + y**4)


def base_slopes(
    x: np.ndarray, y: np.ndarray, eps: float = 1e-5
) -> tuple[np.ndarray, np.ndarray]:
    fx = (base_height(x + eps, y) - base_height(x - eps, y)) / (2.0 * eps)
    fy = (base_height(x, y + eps) - base_height(x, y - eps)) / (2.0 * eps)
    return fx, fy


def normals_from_slopes(fx: np.ndarray, fy: np.ndarray) -> np.ndarray:
    n = np.stack([-fx, -fy, np.ones_like(fx)], axis=-1)
    return n / np.linalg.norm(n, axis=-1, keepdims=True)


def build_triangles(n: int) -> np.ndarray:
    triples: list[tuple[int, int, int]] = []
    for j in range(n - 1):
        for i in range(n - 1):
            a = j * n + i
            b = a + 1
            c = a + n
            d = c + 1
            triples.append((a, b, d))
            triples.append((a, d, c))
    return np.asarray(triples, dtype=np.int32)


def build_mesh(
    n: int = 49, bounds: tuple[float, float] = (-1.0, 1.0)
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    axis = np.linspace(bounds[0], bounds[1], n, dtype=np.float64)
    xx, yy = np.meshgrid(axis, axis)
    vertices = np.stack([xx, yy, base_height(xx, yy)], axis=-1).reshape(-1, 3)
    fx, fy = base_slopes(xx, yy)
    normals = normals_from_slopes(fx, fy).reshape(-1, 3)
    triangles = build_triangles(n)
    return vertices, triangles, normals


def _camera_frame(view: CameraView) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    position = np.asarray(view.position, dtype=np.float64)
    target = np.asarray(view.target, dtype=np.float64)
    up = np.asarray(view.up, dtype=np.float64)
    forward = target - position
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, up)
    right /= np.linalg.norm(right)
    true_up = np.cross(right, forward)
    return position, right, true_up


def camera_ray_directions(view: CameraView) -> np.ndarray:
    position, right, true_up = _camera_frame(view)
    forward = np.asarray(view.target, dtype=np.float64) - position
    forward /= np.linalg.norm(forward)
    half = view.tan_half_angle
    sx = -half + (np.arange(view.width, dtype=np.float64) + 0.5) * (2.0 * half / view.width)
    sy = half - (np.arange(view.height, dtype=np.float64) + 0.5) * (2.0 * half / view.height)
    xx, yy = np.meshgrid(sx, sy)
    rays = forward[None, None, :] + xx[..., None] * right[None, None, :] + yy[..., None] * true_up[None, None, :]
    rays /= np.linalg.norm(rays, axis=-1, keepdims=True)
    return rays.astype(np.float64)


def intersect_heightfield(
    view: CameraView, bounds: tuple[float, float] = (-1.0, 1.0), iterations: int = 28
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return visible surface points, validity mask, and camera->surface rays."""

    position, _, _ = _camera_frame(view)
    directions = camera_ray_directions(view)
    t = -position[2] / directions[..., 2]
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        for _ in range(iterations):
            p = position[None, None, :] + t[..., None] * directions
            z = base_height(p[..., 0], p[..., 1])
            t_new = (z - position[2]) / directions[..., 2]
            bad = ~np.isfinite(t_new)
            t = np.where(bad, t, t_new)
    points = position[None, None, :] + t[..., None] * directions
    valid = (
        np.isfinite(points).all(axis=-1)
        & (t > 0.0)
        & (points[..., 0] >= bounds[0])
        & (points[..., 0] <= bounds[1])
        & (points[..., 1] >= bounds[0])
        & (points[..., 1] <= bounds[1])
    )
    points = np.where(valid[..., None], points, 0.0)
    return points, valid, directions


def interpolate_vertex_normals(
    points: np.ndarray,
    vertex_normals: np.ndarray,
    grid_n: int,
    bounds: tuple[float, float] = (-1.0, 1.0),
) -> np.ndarray:
    """Barycentrically interpolate normals on the regular split-quad triangulation."""

    shape = points.shape[:-1]
    flat = points.reshape(-1, 3)
    gx = (flat[:, 0] - bounds[0]) / (bounds[1] - bounds[0]) * (grid_n - 1)
    gy = (flat[:, 1] - bounds[0]) / (bounds[1] - bounds[0]) * (grid_n - 1)
    gx = np.clip(gx, 0.0, grid_n - 1.0 - 1e-10)
    gy = np.clip(gy, 0.0, grid_n - 1.0 - 1e-10)
    ix = np.floor(gx).astype(np.int64)
    iy = np.floor(gy).astype(np.int64)
    tx = gx - ix
    ty = gy - iy
    idx = iy * grid_n + ix
    n00 = vertex_normals[idx]
    n10 = vertex_normals[idx + 1]
    n01 = vertex_normals[idx + grid_n]
    n11 = vertex_normals[idx + grid_n + 1]
    upper = tx >= ty
    weights = np.empty((flat.shape[0], 4), dtype=np.float64)
    weights[:, 0] = np.where(upper, 1.0 - tx, 1.0 - ty)
    weights[:, 1] = np.where(upper, tx - ty, 0.0)
    weights[:, 2] = np.where(upper, 0.0, tx)
    weights[:, 3] = np.where(upper, ty, ty - tx)
    mixed = weights[:, 0:1] * n00 + weights[:, 1:2] * n10 + weights[:, 2:3] * n01 + weights[:, 3:4] * n11
    mixed /= np.linalg.norm(mixed, axis=-1, keepdims=True)
    return mixed.reshape(shape + (3,))


def normal_difference_magnitude(normals: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Pixel-space normal differential amplitude, in normal-vector units."""

    dh = np.zeros(normals.shape[:-1], dtype=np.float64)
    dv = np.zeros_like(dh)
    dh[:, 1:] = np.linalg.norm(normals[:, 1:] - normals[:, :-1], axis=-1)
    dh[:, :-1] = np.maximum(dh[:, :-1], dh[:, 1:])
    dv[1:, :] = np.linalg.norm(normals[1:, :] - normals[:-1, :], axis=-1)
    dv[:-1, :] = np.maximum(dv[:-1, :], dv[1:, :])
    result = dh + dv
    return np.where(valid, result, 0.0)


def orthonormal_direction_frames(directions: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Stable local tangent frames for reflection directions."""

    ref = np.zeros_like(directions)
    use_y = np.abs(directions[..., 1]) <= 0.92
    ref[..., 1] = 1.0
    ref[~use_y] = np.array([1.0, 0.0, 0.0])
    e1 = np.cross(ref, directions)
    e1 /= np.linalg.norm(e1, axis=-1, keepdims=True)
    e2 = np.cross(directions, e1)
    e2 /= np.linalg.norm(e2, axis=-1, keepdims=True)
    return e1, e2


def reflect(directions: np.ndarray, normals: np.ndarray) -> np.ndarray:
    reflected = directions - 2.0 * np.sum(directions * normals, axis=-1, keepdims=True) * normals
    reflected /= np.linalg.norm(reflected, axis=-1, keepdims=True)
    return reflected


def scene_camera_views(width: int = 64, height: int = 64) -> list[CameraView]:
    return [
        CameraView("view_00_axial", (0.0, 0.0, 3.5), (0.0, 0.0, -0.2), (0.0, 1.0, 0.0), 0.36, width, height),
        CameraView("view_01_oblique", (0.22, -0.18, 3.55), (0.0, 0.0, -0.2), (0.0, 1.0, 0.0), 0.37, width, height),
        CameraView("view_02_close", (0.0, 0.0, 3.25), (0.0, 0.0, -0.2), (0.0, 1.0, 0.0), 0.40, width, height),
    ]


def percentile_summary(values: np.ndarray, mask: np.ndarray) -> dict[str, float]:
    selected = values[mask]
    if selected.size == 0:
        return {"min": 0.0, "mean": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    return {
        "min": float(np.min(selected)),
        "mean": float(np.mean(selected)),
        "p50": float(np.percentile(selected, 50)),
        "p95": float(np.percentile(selected, 95)),
        "max": float(np.max(selected)),
    }


def safe_radians(value: float) -> float:
    return float(math.radians(value))
