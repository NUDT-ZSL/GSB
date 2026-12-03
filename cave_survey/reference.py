"""Independent exact ray-vs-mesh reference AO.

Used by the acceptance verification to cross-check the generator's analytic
probe values and the depth-buffer estimator.  It casts deterministic
Fibonacci hemisphere rays from a surface point against every triangle of the
generated mesh (Möller-Trumbore, vectorized per direction) and reports the
fraction of rays hitting geometry within the sampling radius.  This is a
reference oracle, not part of the interactive pipeline.
"""

from __future__ import annotations

import numpy as np

from .ao import fibonacci_hemisphere, tangent_frames


def ray_mesh_nearest_hit(
    origin: np.ndarray,
    direction: np.ndarray,
    vertices: np.ndarray,
    faces: np.ndarray,
    max_t: float,
    eps: float = 1e-4,
) -> float | None:
    """Nearest positive ray/triangle hit distance within ``max_t`` or None."""
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    e1 = v1 - v0
    e2 = v2 - v0
    p = np.cross(direction[None, :], e2)
    det = np.sum(e1 * p, axis=1)
    valid = np.abs(det) > 1e-12
    inv_det = np.zeros_like(det)
    inv_det[valid] = 1.0 / det[valid]
    tvec = origin[None, :] - v0
    u = np.sum(tvec * p, axis=1) * inv_det
    q = np.cross(tvec, e1)
    v = np.sum(direction[None, :] * q, axis=1) * inv_det
    t = np.sum(e2 * q, axis=1) * inv_det
    hit = (
        valid
        & (u >= -1e-6) & (u <= 1.0 + 1e-6)
        & (v >= -1e-6) & (u + v <= 1.0 + 1e-6)
        & (t > eps) & (t <= max_t)
    )
    if not hit.any():
        return None
    return float(t[hit].min())


def exact_ao_at_point(
    point: np.ndarray,
    normal: np.ndarray,
    vertices: np.ndarray,
    faces: np.ndarray,
    radius: float,
    samples: int = 512,
) -> dict:
    """Exact geometric radius-limited AO fraction at one surface point."""
    point = np.asarray(point, dtype=np.float64)
    normal = np.asarray(normal, dtype=np.float64)
    normal /= np.linalg.norm(normal)
    t1, t2 = tangent_frames(normal[None, :])
    t1, t2 = t1[0], t2[0]
    dirs_local = fibonacci_hemisphere(samples)
    blocked = 0
    hit_distances: list[float] = []
    for k in range(samples):
        lx, ly, lz = dirs_local[k]
        direction = lx * t1 + ly * t2 + lz * normal
        direction /= np.linalg.norm(direction)
        hit_t = ray_mesh_nearest_hit(point, direction, vertices, faces, radius)
        if hit_t is not None:
            blocked += 1
            hit_distances.append(hit_t)
    return {
        "ao_exact": blocked / samples,
        "blocked": blocked,
        "samples": samples,
        "mean_hit_distance": float(np.mean(hit_distances)) if hit_distances else None,
    }


def exact_ao_for_probes(dataset, samples: int = 512) -> list[dict]:
    rows = []
    for probe in dataset.truth:
        result = exact_ao_at_point(
            np.asarray(probe["world"], dtype=np.float64),
            np.asarray(probe["normal"], dtype=np.float64),
            dataset.vertices,
            dataset.faces,
            dataset.cfg.radius,
            samples=samples,
        )
        rows.append({
            "id": probe["id"],
            "session": probe["session"],
            "expected_analytic": probe["expected_ao"],
            **result,
            "abs_diff_vs_analytic": abs(result["ao_exact"] - probe["expected_ao"]),
        })
    return rows
