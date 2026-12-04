"""Essential-matrix estimation, RANSAC outlier rejection and pose recovery."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .geometry import epipolar_errors, normalize_points, skew, to_homogeneous


@dataclass
class PoseResult:
    frame_pair: tuple[int, int]
    reliable: bool
    reason: str = ""
    R: np.ndarray | None = None
    t: np.ndarray | None = None
    E: np.ndarray | None = None
    inlier_mask: np.ndarray | None = None
    inlier_rate: float = 0.0
    num_inliers: int = 0
    num_matches: int = 0
    ambiguity: bool = False
    candidate_scores: list = field(default_factory=list)


def _normalization_transform(points_uv: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    centroid = points_uv.mean(axis=0)
    scale = np.sqrt(2.0) / np.mean(np.linalg.norm(points_uv - centroid, axis=1))
    T = np.array(
        [
            [scale, 0.0, -scale * centroid[0]],
            [0.0, scale, -scale * centroid[1]],
            [0.0, 0.0, 1.0],
        ]
    )
    return T, (to_homogeneous(points_uv) @ T.T)[:, :2]


def estimate_essential(pts0_uv: np.ndarray, pts1_uv: np.ndarray, K: np.ndarray) -> np.ndarray:
    """Normalized 8-point algorithm on normalized image coordinates."""
    x0 = normalize_points(pts0_uv, K)
    x1 = normalize_points(pts1_uv, K)
    T0, x0n = _normalization_transform(x0)
    T1, x1n = _normalization_transform(x1)

    rows = []
    for (x, y), (xp, yp) in zip(x0n, x1n):
        # Row of the Kronecker product x' (kron) x, with x' = (xp, yp, 1).
        rows.append([xp * x, xp * y, xp, yp * x, yp * y, yp, x, y, 1.0])
    A = np.asarray(rows, dtype=np.float64)
    _, _, vt = np.linalg.svd(A)
    E_flat = vt[-1]
    E_norm = E_flat.reshape(3, 3)
    # Enforce rank-2 with equal singular values.
    # E = T1^T * E_normalized * T0 because x'^T E x = (T1 x')^T En (T0 x).
    u, _, vh = np.linalg.svd(T1.T @ E_norm @ T0)
    E = u @ np.diag([1.0, 1.0, 0.0]) @ vh
    return E


def decompose_essential(E: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    u, _, vh = np.linalg.svd(E)
    if np.linalg.det(u) < 0:
        u[:, -1] *= -1.0
    if np.linalg.det(vh) < 0:
        vh[-1, :] *= -1.0
    w = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    R1 = u @ w @ vh
    R2 = u @ w.T @ vh
    t = u[:, 2]
    return [(R1, t), (R1, -t), (R2, t), (R2, -t)]


def _cheirality_count(R: np.ndarray, t: np.ndarray, pts0: np.ndarray, pts1: np.ndarray) -> int:
    """Count points with positive depth in both camera frames (normalized coords)."""
    count = 0
    P0 = np.hstack([np.eye(3), np.zeros((3, 1))])
    P1 = np.hstack([R, t.reshape(3, 1)])
    for p0, p1 in zip(pts0, pts1):
        u0, v0 = p0
        u1, v1 = p1
        A = np.vstack([
            u0 * P0[2] - P0[0],
            v0 * P0[2] - P0[1],
            u1 * P1[2] - P1[0],
            v1 * P1[2] - P1[1],
        ])
        try:
            _, _, vt = np.linalg.svd(A)
        except np.linalg.LinAlgError:
            continue
        Xh = vt[-1]
        if abs(Xh[3]) < 1e-12:
            continue
        X = Xh[:3] / Xh[3]
        if X[2] > 0 and float((R @ X + t)[2]) > 0:
            count += 1
    return count


def _ransac_essential(pts0: np.ndarray, pts1: np.ndarray, K: np.ndarray, cfg: dict,
                      known_direction: np.ndarray | None = None
                      ) -> tuple[np.ndarray | None, np.ndarray, list]:
    rng = np.random.default_rng(0)
    iterations = cfg["ransac_iterations"]
    threshold = cfg["epipolar_threshold_px"]
    n = pts0.shape[0]
    best_E, best_mask, best_score = None, np.zeros(n, dtype=bool), -1
    score_trace = []

    def direction_cost(matrix_E: np.ndarray) -> float:
        if known_direction is None:
            return 0.0
        candidates = decompose_essential(matrix_E)
        unit_dir = np.asarray(known_direction, dtype=np.float64)
        unit_dir /= np.linalg.norm(unit_dir)
        # Best achievable alignment of any decomposition with the known motion.
        return max(
            float(np.dot(c[1] / np.linalg.norm(c[1]), unit_dir)) for c in candidates
        )

    for done in range(iterations):
        sample = rng.choice(n, size=min(8, n), replace=False)
        if np.unique(sample).size < 8:
            continue
        try:
            E = estimate_essential(pts0[sample], pts1[sample], K)
        except np.linalg.LinAlgError:
            continue
        errors = epipolar_errors(E, pts0, pts1, K)
        mask = errors <= threshold
        score = int(mask.sum())
        score_trace.append(score)
        # Under the known stage-motion prior, reject models whose translation
        # cannot align with the physical direction, breaking degenerate ties
        # where a wrong essential matrix explains nearly as many points.
        aligned = direction_cost(E) if known_direction is not None else 1.0
        direction_ok = known_direction is None or aligned > 0.75
        if direction_ok and score > best_score:
            best_score, best_E, best_mask = score, E, mask
    if best_E is not None and best_mask.sum() >= 8:
        # Least-squares refit can be numerically worse than the 8-point sample
        # model under small-baseline / near-planar geometry: keep whichever
        # model explains more inliers (guard against ill-conditioned refits).
        sample_E, sample_mask = best_E, best_mask
        refit_E = estimate_essential(pts0[best_mask], pts1[best_mask], K)
        refit_mask = epipolar_errors(refit_E, pts0, pts1, K) <= threshold
        if refit_mask.sum() > sample_mask.sum():
            best_E, best_mask = refit_E, refit_mask
        else:
            best_E, best_mask = sample_E, sample_mask
    return best_E, best_mask, score_trace


def recover_relative_pose(frame_pair: tuple[int, int], pts0: np.ndarray, pts1: np.ndarray,
                          K: np.ndarray, cfg: dict, min_matches: int,
                          known_translation_direction: np.ndarray | None = None) -> PoseResult:
    n = pts0.shape[0]
    result = PoseResult(frame_pair=frame_pair, reliable=False, num_matches=n)
    if n < min_matches:
        result.reason = (
            f"insufficient_matches: {n} matches < min_matches {min_matches}"
        )
        return result

    E, inlier_mask, score_trace = _ransac_essential(
        pts0, pts1, K, cfg, known_direction=known_translation_direction
    )
    num_inliers = int(inlier_mask.sum())
    result.E, result.inlier_mask, result.num_inliers = E, inlier_mask, num_inliers
    result.inlier_rate = num_inliers / n
    result.candidate_scores = score_trace

    if E is None or num_inliers < cfg["min_inliers"]:
        result.reason = (
            f"low_inliers: {num_inliers} inliers < min_inliers {cfg['min_inliers']}"
        )
        return result

    candidates = decompose_essential(E)
    x0 = normalize_points(pts0[inlier_mask], K)
    x1 = normalize_points(pts1[inlier_mask], K)
    cheiral = [_cheirality_count(R, t, x0, x1) for R, t in candidates]

    # The microscope stage motion direction is a known physical prior. When
    # cheirality alone cannot separate the four essential-matrix solutions,
    # prefer the candidate whose unit translation aligns with that direction.
    if known_translation_direction is not None:
        direction = np.asarray(known_translation_direction, dtype=np.float64)
        direction /= np.linalg.norm(direction)
        ranked = sorted(
            range(4),
            key=lambda i: (
                cheiral[i],
                float(np.dot(candidates[i][1] / np.linalg.norm(candidates[i][1]), direction)),
            ),
            reverse=True,
        )
        best_idx = ranked[0]
        runner_up = ranked[1]
        best_score, second_score = cheiral[best_idx], cheiral[runner_up]
    else:
        order = np.argsort(cheiral)[::-1]
        best_idx, runner_up = order[0], order[1]
        best_score, second_score = cheiral[best_idx], cheiral[runner_up]
    result.candidate_scores = [
        {
            "candidate": i,
            "cheirality_points": cheiral[i],
            "translation_direction_alignment": (
                float(np.dot(
                    candidates[i][1] / np.linalg.norm(candidates[i][1]),
                    direction,
                )) if known_translation_direction is not None else None
            ),
        }
        for i in range(4)
    ]
    # Ambiguous when two decompositions are nearly equally supported.
    direction_aligned = (
        known_translation_direction is None
        or float(np.dot(
            candidates[best_idx][1] / np.linalg.norm(candidates[best_idx][1]), direction
        )) > 0.8
    )
    if (
        best_score > 0
        and second_score / best_score >= cfg["ambiguity_ratio"]
        and not direction_aligned
    ):
        result.ambiguity = True
        result.reason = (
            f"decomposition_ambiguity: top cheirality {best_score} vs runner-up {second_score}"
        )
        return result
    if best_score == 0:
        result.reason = "decomposition_ambiguity: no cheiral-positive solution"
        return result

    R, t = candidates[best_idx]
    result.R, result.t, result.reliable = R, t / np.linalg.norm(t), True
    result.reason = "ok"
    return result
