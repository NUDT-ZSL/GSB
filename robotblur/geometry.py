"""Camera / geometry helpers shared by the generator and the motion kernel.

Convention (OpenCV-style): camera coordinates have x right, y down and z
forward; a pinhole projection is ``u = cx + fx * X / Z``.
"""

from __future__ import annotations

import numpy as np


def make_intrinsics(width: int, height: int, fx: float = 260.0,
                    fy: float | None = None) -> np.ndarray:
    fy = fx if fy is None else fy
    return np.array([[fx, 0.0, width / 2.0],
                     [0.0, fy, height / 2.0],
                     [0.0, 0.0, 1.0]], dtype=np.float64)


def look_at(eye: np.ndarray, target: np.ndarray,
            up_world: np.ndarray = (0.0, -1.0, 0.0)) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(R, t)`` with ``P_cam = R @ P_world + t``.

    The camera looks along ``+z_cam``; ``up_world`` points toward the top of
    the image (world ``-y`` in this scene's y-down convention).
    """
    eye = np.asarray(eye, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)
    up = np.asarray(up_world, dtype=np.float64)
    z_axis = target - eye
    z_axis /= np.linalg.norm(z_axis)
    x_axis = np.cross(z_axis, up)
    x_axis /= np.linalg.norm(x_axis)
    y_axis = np.cross(z_axis, x_axis)
    y_axis /= np.linalg.norm(y_axis)
    rotation = np.stack([x_axis, y_axis, z_axis], axis=0)
    translation = -rotation @ eye
    return rotation, translation


def camera_for_view(view: str, target: np.ndarray | None = None,
                    distance: float = 3.5) -> tuple[np.ndarray, np.ndarray]:
    """Preset teacher viewpoints.

    ``front`` is the canonical identity camera at the origin (the geometry
    tuned in the reference scene); ``side``/``high`` orbit the robot so the
    camera-matrix / depth-reprojection path is exercised under perspective.
    """
    if view == "front":
        return np.eye(3, dtype=np.float64), np.zeros(3, dtype=np.float64)
    target = np.array([0.0, -0.20, 3.40]) if target is None else np.asarray(target, float)
    presets = {
        "side": np.array([2.80, -0.15, 0.80]),
        "high": np.array([-0.80, -1.65, 0.60]),
    }
    if view not in presets:
        raise ValueError(f"unknown camera view {view!r}; choose from "
                         f"{['front', 'side', 'high']}")
    return look_at(presets[view], target)


def camera_center(rotation: np.ndarray, translation: np.ndarray) -> np.ndarray:
    return -rotation.T @ translation


def project_points(points_world: np.ndarray, k_matrix: np.ndarray,
                   rotation: np.ndarray, translation: np.ndarray
                   ) -> tuple[np.ndarray, np.ndarray]:
    """Project world points to pixel coords and camera-space depth."""
    p_cam = points_world @ rotation.T + translation
    z = p_cam[..., 2]
    uv = np.stack([
        k_matrix[0, 2] + k_matrix[0, 0] * p_cam[..., 0] / z,
        k_matrix[1, 2] + k_matrix[1, 1] * p_cam[..., 1] / z,
    ], axis=-1)
    return uv, z


def unproject_pixels(uv: np.ndarray, depth: np.ndarray,
                     k_matrix: np.ndarray) -> np.ndarray:
    """Back-project pixels with metric camera depth into camera coordinates."""
    fx, fy = k_matrix[0, 0], k_matrix[1, 1]
    cx, cy = k_matrix[0, 2], k_matrix[1, 2]
    u = uv[..., 0]
    v = uv[..., 1]
    return np.stack([
        depth * (u - cx) / fx,
        depth * (v - cy) / fy,
        depth,
    ], axis=-1)


def cam_to_world(p_cam: np.ndarray, rotation: np.ndarray,
                 translation: np.ndarray) -> np.ndarray:
    return (p_cam - translation) @ rotation


def rotate_about_axis(points: np.ndarray, origin: np.ndarray, axis: np.ndarray,
                      angle: float | np.ndarray) -> np.ndarray:
    """Rotate points about a unit axis through ``origin`` (Rodrigues).

    ``angle`` may be scalar or broadcastable to ``points.shape[:-1]``.
    """
    origin = np.asarray(origin, dtype=np.float64)
    axis = np.asarray(axis, dtype=np.float64)
    axis = axis / np.linalg.norm(axis)
    relative = np.asarray(points, dtype=np.float64) - origin
    cos_a = np.cos(angle)[..., None] if np.ndim(angle) else np.cos(angle)
    sin_a = np.sin(angle)[..., None] if np.ndim(angle) else np.sin(angle)
    if np.ndim(angle) == 0:
        cos_a = np.cos(float(angle))
        sin_a = np.sin(float(angle))
        cross = np.cross(axis, relative)
        dot = relative @ axis
        rotated = (relative * cos_a
                   + cross * sin_a
                   + axis * dot[..., None] * (1.0 - cos_a))
    else:
        cross = np.cross(axis, relative)
        dot = relative @ axis
        rotated = (relative * cos_a
                   + cross * sin_a
                   + axis * dot[..., None] * (1.0 - cos_a))
    return origin + rotated


def cone_weight(t: np.ndarray, t_center: float, exposure: float) -> np.ndarray:
    """Triangular (cone) temporal kernel with support the exposure interval."""
    half = max(float(exposure) / 2.0, 1e-12)
    return np.clip(1.0 - np.abs(np.asarray(t, dtype=np.float64) - t_center) / half,
                   0.0, 1.0)


def sample_time_grid(n: np.ndarray, k: int, t_open: float,
                     exposure: float) -> np.ndarray:
    """Time of the ``k``-th (0-based) cell-center sample for per-pixel counts."""
    n_safe = np.maximum(np.asarray(n, dtype=np.float64), 1.0)
    return t_open + (float(k) + 0.5) * exposure / n_safe


def bilinear_sample(image: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Bilinear sample ``image`` (H,W,C) at coordinate arrays ``xs, ys``."""
    height, width = image.shape[:2]
    x0 = np.floor(xs).astype(np.int64)
    y0 = np.floor(ys).astype(np.int64)
    fx = xs - x0
    fy = ys - y0
    x0c = np.clip(x0, 0, width - 1)
    x1c = np.clip(x0 + 1, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    y1c = np.clip(y0 + 1, 0, height - 1)
    ia = image[y0c, x0c]
    ib = image[y0c, x1c]
    ic = image[y1c, x0c]
    id_ = image[y1c, x1c]
    w00 = ((1.0 - fx) * (1.0 - fy))[..., None]
    w10 = (fx * (1.0 - fy))[..., None]
    w01 = ((1.0 - fx) * fy)[..., None]
    w11 = (fx * fy)[..., None]
    return ia * w00 + ib * w10 + ic * w01 + id_ * w11
