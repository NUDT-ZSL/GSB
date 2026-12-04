"""Independent reference triangulation.

Deliberately different from the kernel's homogeneous DLT: back-projects
normalized viewing rays and solves the closest-point-to-all-rays least
squares problem (a normal-equation formulation, no SVD stack).
"""

from __future__ import annotations

import numpy as np


def _back_project_ray(uv: np.ndarray, K: np.ndarray, R: np.ndarray, t: np.ndarray
                      ) -> tuple[np.ndarray, np.ndarray]:
    """Return camera centre C and unit ray direction d in world coordinates."""
    hom = np.linalg.inv(K) @ np.array([uv[0], uv[1], 1.0])
    direction_cam = hom / np.linalg.norm(hom)
    direction_world = R.T @ direction_cam
    direction_world /= np.linalg.norm(direction_world)
    centre = -R.T @ np.asarray(t, dtype=np.float64).ravel()
    return centre, direction_world


def ray_triangulate(observations: list, K: np.ndarray) -> np.ndarray:
    """Least-squares point minimizing perpendicular distance to all rays.

    observations: list of (frame_id, R, t, uv).
    Solves (sum(I - d d^T)) X = sum((I - d d^T) C) via normal equations.
    """
    lhs = np.zeros((3, 3))
    rhs = np.zeros(3)
    centres, rays = [], []
    for _frame_id, R, t, uv in observations:
        centre, direction = _back_project_ray(np.asarray(uv, dtype=np.float64), K, R, t)
        centres.append(centre)
        rays.append(direction)
        projector = np.eye(3) - np.outer(direction, direction)
        lhs += projector
        rhs += projector @ centre
    try:
        point = np.linalg.solve(lhs, rhs)
    except np.linalg.LinAlgError as exc:
        raise np.linalg.LinAlgError(f"ray system singular: {exc}") from exc
    return point


def reference_triangulate_tracks(tracks: dict, poses: dict, K: np.ndarray,
                                 min_observations: int = 2) -> list[dict]:
    """Triangulate every usable track with the independent ray formulation."""
    results = []
    for track_id, observations_uv in tracks.items():
        frame_ids = sorted(observations_uv)
        usable = [(fid, *poses[fid], observations_uv[fid]) for fid in frame_ids if fid in poses]
        entry = {
            "track_id": track_id,
            "frame_ids": frame_ids,
            "accepted_input": len(usable) >= min_observations,
            "coordinates_mm": None,
            "depth_mm": None,
            "ray_residual_mm": None,
            "error": None,
        }
        if len(usable) < min_observations:
            entry["error"] = f"insufficient_correspondences: {len(usable)} views"
            results.append(entry)
            continue
        try:
            point = ray_triangulate(usable, K)
        except np.linalg.LinAlgError as exc:
            entry["error"] = f"numeric_failure: {exc}"
            results.append(entry)
            continue
        depths = [float((R @ point + t)[2]) for _fid, R, t, _uv in usable]
        residuals = []
        for _fid, R, t, uv in usable:
            centre, direction = _back_project_ray(np.asarray(uv, dtype=np.float64), K, R, t)
            projector = np.eye(3) - np.outer(direction, direction)
            residuals.append(float(np.linalg.norm(projector @ (point - centre))))
        entry["coordinates_mm"] = [float(v) for v in point]
        entry["depth_mm"] = depths
        entry["ray_residual_mm"] = float(np.sqrt(np.mean(np.square(residuals))))
        results.append(entry)
    return results
