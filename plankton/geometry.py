"""Shared projective geometry helpers."""

from __future__ import annotations

import numpy as np


def camera_matrix(cfg: dict) -> np.ndarray:
    cam = cfg["camera"]
    return np.array(
        [
            [cam["fx"], 0.0, cam["cx"]],
            [0.0, cam["fy"], cam["cy"]],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )


def to_homogeneous(points: np.ndarray) -> np.ndarray:
    points = np.asarray(points, dtype=np.float64)
    if points.ndim == 1:
        points = points.reshape(1, -1)
    return np.hstack([points, np.ones((points.shape[0], 1))])


def project_points(points_world: np.ndarray, K: np.ndarray, R: np.ndarray, t: np.ndarray) -> np.ndarray:
    """Project 3D world points to pixel coordinates under camera [R | t]."""
    pts = np.asarray(points_world, dtype=np.float64)
    cam_pts = pts @ R.T + np.asarray(t, dtype=np.float64).reshape(1, 3)
    depth = cam_pts[:, 2]
    uvw = cam_pts @ K.T
    with np.errstate(divide="ignore", invalid="ignore"):
        uv = uvw[:, :2] / np.where(np.abs(uvw[:, 2:3]) < 1e-12, np.nan, uvw[:, 2:3])
    return uv, depth


def normalize_points(points_uv: np.ndarray, K: np.ndarray) -> np.ndarray:
    """Pixel coordinates to normalized image plane coordinates K^-1 * [u, v, 1]."""
    hom = to_homogeneous(points_uv)
    normalized = hom @ np.linalg.inv(K).T
    return normalized[:, :2]


def skew(v: np.ndarray) -> np.ndarray:
    x, y, z = np.asarray(v, dtype=np.float64).ravel()
    return np.array(
        [
            [0.0, -z, y],
            [z, 0.0, -x],
            [-y, x, 0.0],
        ],
        dtype=np.float64,
    )


def rotation_x(angle_rad: float) -> np.ndarray:
    c, s = np.cos(angle_rad), np.sin(angle_rad)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]])


def rotation_y(angle_rad: float) -> np.ndarray:
    c, s = np.cos(angle_rad), np.sin(angle_rad)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])


def rotation_z(angle_rad: float) -> np.ndarray:
    c, s = np.cos(angle_rad), np.sin(angle_rad)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


def essential_from_Rt(R: np.ndarray, t: np.ndarray) -> np.ndarray:
    t = np.asarray(t, dtype=np.float64).ravel()
    return skew(t / np.linalg.norm(t)) @ R


def epipolar_errors(E: np.ndarray, pts0: np.ndarray, pts1: np.ndarray, K: np.ndarray) -> np.ndarray:
    """Sampson distance in pixels for each correspondence."""
    x0 = to_homogeneous(normalize_points(pts0, K))
    x1 = to_homogeneous(normalize_points(pts1, K))
    Ex0 = x0 @ E.T
    Et_x1 = x1 @ E
    numerator = np.einsum("ni,ni->n", x1, Ex0) ** 2
    denom = Ex0[:, 0] ** 2 + Ex0[:, 1] ** 2 + Et_x1[:, 0] ** 2 + Et_x1[:, 1] ** 2
    denom = np.maximum(denom, 1e-12)
    # Sampson distance on normalized plane, converted back to pixels via mean focal length.
    focal = 0.5 * (K[0, 0] + K[1, 1])
    return np.sqrt(numerator / denom) * focal


def reprojection_errors(point_world: np.ndarray, observations: list, K: np.ndarray) -> np.ndarray:
    """observations: list of (frame_id, R, t, uv). Returns per-observation pixel errors."""
    errors = []
    for _frame_id, R, t, uv in observations:
        proj, _depth = project_points(point_world.reshape(1, 3), K, R, t)
        errors.append(float(np.linalg.norm(proj[0] - np.asarray(uv, dtype=np.float64))))
    return np.asarray(errors, dtype=np.float64)


def view_rays(point_world: np.ndarray, observations: list) -> np.ndarray:
    """Unit viewing rays from each camera centre toward the point."""
    rays = []
    for _frame_id, R, t, _uv in observations:
        centre = -R.T @ np.asarray(t, dtype=np.float64).ravel()
        direction = point_world - centre
        rays.append(direction / max(np.linalg.norm(direction), 1e-12))
    return np.asarray(rays, dtype=np.float64)


def parallax_angle_deg(point_world: np.ndarray, observations: list) -> float:
    """Largest angle (degrees) between any two viewing rays of the point."""
    rays = view_rays(point_world, observations)
    if rays.shape[0] < 2:
        return 0.0
    dots = np.clip(rays @ rays.T, -1.0, 1.0)
    iu = np.triu_indices(rays.shape[0], k=1)
    cosines = dots[iu]
    return float(np.degrees(np.arccos(np.min(cosines))))
