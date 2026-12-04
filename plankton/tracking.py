"""Motion-prediction guided feature tracking across consecutive frames.

Raw descriptor ratio matching breaks when Harris corners drift by a pixel or
two between frames. Once a relative pose is known, the epipolar line and the
dominant stage motion restrict where a matched keypoint can land. This module
recovers those near-epipolar matches with a relaxed ratio test, keeping
multi-frame tracks alive without introducing arbitrary correspondences.
"""

from __future__ import annotations

import numpy as np

from .features import Match


def guided_matches(kps0, kps1, seed_matches, K, E, cfg, search_radius_px: float = 12.0):
    if E is None or not seed_matches:
        return list(seed_matches)
    d0 = np.vstack([kp.descriptor for kp in kps0])
    d1 = np.vstack([kp.descriptor for kp in kps1])
    uv0 = np.vstack([kp.uv for kp in kps0])
    uv1 = np.vstack([kp.uv for kp in kps1])
    distances_sq = np.maximum(
        np.sum(d0 * d0, axis=1)[:, None]
        + np.sum(d1 * d1, axis=1)[None, :]
        - 2.0 * d0 @ d1.T,
        0.0,
    )

    x0 = np.hstack([uv0, np.ones((uv0.shape[0], 1))]) @ np.linalg.inv(K).T
    x1 = np.hstack([uv1, np.ones((uv1.shape[0], 1))]) @ np.linalg.inv(K).T
    Ex0 = x0 @ E.T
    Et_x1 = x1 @ E
    denom = (
        Ex0[:, 0, None] ** 2
        + Ex0[:, 1, None] ** 2
        + Et_x1[None, :, 0] ** 2
        + Et_x1[None, :, 1] ** 2
    )
    numerator = (x0 @ E.T @ x1.T) ** 2
    focal = 0.5 * (K[0, 0] + K[1, 1])
    epi_dist = np.sqrt(numerator / np.maximum(denom, 1e-12)) * focal

    existing_0 = {m.index0 for m in seed_matches}
    existing_1 = {m.index1 for m in seed_matches}
    ratio_threshold = cfg["ratio_threshold"] + 0.06
    extra = []
    for i in range(len(kps0)):
        if i in existing_0:
            continue
        candidates = np.where(epi_dist[i] <= search_radius_px)[0]
        candidates = np.array([j for j in candidates if j not in existing_1])
        if candidates.size < 2:
            continue
        order = candidates[np.argsort(distances_sq[i, candidates])]
        best_j, second_j = order[0], order[1]
        best_d = float(np.sqrt(distances_sq[i, best_j]))
        second_d = float(np.sqrt(distances_sq[i, second_j]))
        ratio = best_d / max(second_d, 1e-12)
        if ratio <= ratio_threshold and best_d < 0.9:
            extra.append(
                Match(
                    index0=i,
                    index1=int(best_j),
                    uv0=kps0[i].uv.copy(),
                    uv1=kps1[int(best_j)].uv.copy(),
                    distance=best_d,
                    ratio=ratio,
                )
            )
            existing_0.add(i)
            existing_1.add(int(best_j))
    return list(seed_matches) + extra
