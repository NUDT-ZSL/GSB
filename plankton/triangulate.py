"""Multi-view triangulation, track building and point-level acceptance checks."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .geometry import parallax_angle_deg, project_points, reprojection_errors


@dataclass
class PointRecord:
    track_id: int
    coordinates_mm: np.ndarray
    frame_ids: list[int]
    parallax_deg: float
    reprojection_error_px: float
    per_view_errors_px: list
    accepted: bool
    reject_reasons: list = field(default_factory=list)


def projection_matrix(K: np.ndarray, R: np.ndarray, t: np.ndarray) -> np.ndarray:
    return K @ np.hstack([R, np.asarray(t, dtype=np.float64).reshape(3, 1)])


def dlt_triangulate(observations: list, K: np.ndarray) -> np.ndarray:
    """Homogeneous linear DLT over an arbitrary number of views.

    observations: list of (frame_id, R, t, uv).
    """
    rows = []
    for _frame_id, R, t, uv in observations:
        P = projection_matrix(K, R, t)
        u, v = uv
        rows.append(u * P[2] - P[0])
        rows.append(v * P[2] - P[1])
    A = np.asarray(rows, dtype=np.float64)
    _, _, vt = np.linalg.svd(A)
    X = vt[-1]
    if abs(X[3]) < 1e-12:
        raise np.linalg.LinAlgError("point at infinity (homogeneous coordinate ~ 0)")
    return X[:3] / X[3]


def refine_point(point: np.ndarray, observations: list, K: np.ndarray,
                 iterations: int) -> np.ndarray:
    """Gauss-Newton refinement on the reprojection residual (no external libs)."""
    x = point.copy()
    damping = 1e-6
    for _ in range(iterations):
        residual = []
        jacobian = []
        for _frame_id, R, t, uv in observations:
            cam = R @ x + t
            z = cam[2]
            if z <= 1e-9:
                return x
            proj = K @ cam
            u_pred, v_pred = proj[0] / z, proj[1] / z
            residual.extend([u_pred - uv[0], v_pred - uv[1]])
            # d(proj_uv)/d(cam) then d(cam)/d(x) = R.
            duv_dcam = np.array(
                [
                    [K[0, 0] / z, 0.0, -K[0, 0] * cam[0] / (z * z)],
                    [0.0, K[1, 1] / z, -K[1, 1] * cam[1] / (z * z)],
                ]
            )
            jacobian.append(duv_dcam @ R)
        residual = np.asarray(residual)
        J = np.vstack(jacobian)
        JtJ = J.T @ J + damping * np.eye(3)
        try:
            delta = np.linalg.solve(JtJ, -J.T @ residual)
        except np.linalg.LinAlgError:
            break
        x = x + delta
    return x


def build_tracks(frame_keypoints: dict, frame_matches: dict) -> dict:
    """Union-find chains of matched keypoints across consecutive frames.

    frame_keypoints: {frame_id: list[Keypoint]}.
    frame_matches: {(i, i+1): list[Match]}.
    Returns {track_id: {frame_id: uv}}.
    """
    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def find(node: tuple[int, int]) -> tuple[int, int]:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(a: tuple[int, int], b: tuple[int, int]) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for (f0, f1), matches in frame_matches.items():
        for match in matches:
            union((f0, match.index0), (f1, match.index1))

    tracks: dict[tuple, dict] = {}
    for (frame_id, kp_index), _ in list(parent.items()):
        root = find((frame_id, kp_index))
        tracks.setdefault(root, {})[frame_id] = frame_keypoints[frame_id][kp_index].uv.copy()
    return {idx: obs for idx, obs in enumerate(tracks.values())}


def triangulate_tracks(tracks: dict, poses: dict, K: np.ndarray, cfg: dict) -> list[PointRecord]:
    """Triangulate every track; reject points failing parallax/depth/reprojection gates."""
    records = []
    min_parallax = cfg["min_parallax_deg"]
    max_reproj = cfg["max_reprojection_error_px"]
    min_obs = cfg["min_observations"]
    refine_iters = cfg["refine_iters"]

    for point_id, observations_uv in tracks.items():
        frame_ids = sorted(observations_uv)
        usable = [(fid, *poses[fid], observations_uv[fid]) for fid in frame_ids if fid in poses]
        reject_reasons = []
        if len(usable) < min_obs:
            reject_reasons.append(
                f"insufficient_correspondences: {len(usable)} views < {min_obs}"
            )
            records.append(
                PointRecord(point_id, np.full(3, np.nan), frame_ids, 0.0, np.inf, [],
                            False, reject_reasons)
            )
            continue
        try:
            point = dlt_triangulate(usable, K)
        except np.linalg.LinAlgError as exc:
            records.append(
                PointRecord(point_id, np.full(3, np.nan), frame_ids, 0.0, np.inf, [],
                            False, [f"triangulation_numeric_failure: {exc}"])
            )
            continue
        point = refine_point(point, usable, K, refine_iters)

        depths = []
        for _fid, R, t, _uv in usable:
            depths.append(float((R @ point + t)[2]))
        if any(d <= 0.0 for d in depths):
            reject_reasons.append(f"negative_depth: per-view depths {np.round(depths, 4).tolist()}")

        per_view = reprojection_errors(point, usable, K)
        rms = float(np.sqrt(np.mean(per_view**2)))
        if rms > max_reproj:
            reject_reasons.append(
                f"reprojection_error: {rms:.3f}px > {max_reproj}px"
            )
        parallax = parallax_angle_deg(point, usable)
        if parallax < min_parallax:
            reject_reasons.append(
                f"small_parallax: {parallax:.3f}deg < {min_parallax}deg"
            )
        records.append(
            PointRecord(
                track_id=point_id,
                coordinates_mm=point,
                frame_ids=frame_ids,
                parallax_deg=parallax,
                reprojection_error_px=rms,
                per_view_errors_px=[float(v) for v in per_view],
                accepted=not reject_reasons,
                reject_reasons=reject_reasons,
            )
        )
    return records
