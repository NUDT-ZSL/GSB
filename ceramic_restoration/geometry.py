from __future__ import annotations

import numpy as np


def closest_points_on_triangles(
    queries: np.ndarray,
    vertices: np.ndarray,
    faces: np.ndarray,
    *,
    chunk_size: int = 64,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return closest mesh points and face/barycentric coordinates.

    This is an exact point-to-triangle implementation (Ericson's barycentric
    formulation), vectorized over the query chunk and all faces.  It avoids a
    SciPy dependency while remaining deterministic.
    """

    queries = np.asarray(queries, dtype=np.float64)
    vertices = np.asarray(vertices, dtype=np.float64)
    faces = np.asarray(faces, dtype=np.int64)
    a = vertices[faces[:, 0]]
    b = vertices[faces[:, 1]]
    c = vertices[faces[:, 2]]
    ab = b - a
    ac = c - a

    all_points = np.empty_like(queries)
    all_faces = np.empty(len(queries), dtype=np.int64)
    all_bary = np.empty((len(queries), 3), dtype=np.float64)
    all_dist2 = np.empty(len(queries), dtype=np.float64)

    for start in range(0, len(queries), chunk_size):
        stop = min(start + chunk_size, len(queries))
        p = queries[start:stop, None, :]
        ap = p - a[None, :, :]
        d1 = np.sum(ab[None, :, :] * ap, axis=2)
        d2 = np.sum(ac[None, :, :] * ap, axis=2)

        bp = p - b[None, :, :]
        d3 = np.sum(ab[None, :, :] * bp, axis=2)
        d4 = np.sum(ac[None, :, :] * bp, axis=2)

        cp = p - c[None, :, :]
        d5 = np.sum(ab[None, :, :] * cp, axis=2)
        d6 = np.sum(ac[None, :, :] * cp, axis=2)

        vc = d1 * d4 - d3 * d2
        vb = d5 * d2 - d1 * d6
        va = d3 * d6 - d5 * d4
        denom = va + vb + vc
        safe_denom = np.where(np.abs(denom) < 1.0e-30, 1.0, denom)
        v = vb / safe_denom
        w = vc / safe_denom
        u = 1.0 - v - w

        closest = a[None, :, :] + v[:, :, None] * ab[None, :, :] + w[:, :, None] * ac[None, :, :]
        closest = closest.copy()
        bary_u = u.copy()
        bary_v = v.copy()
        bary_w = w.copy()

        mask_a = (d1 <= 0.0) & (d2 <= 0.0)
        bary_u[mask_a] = 1.0
        bary_v[mask_a] = 0.0
        bary_w[mask_a] = 0.0
        a_bcast = np.broadcast_to(a[None, :, :], closest.shape)
        b_bcast = np.broadcast_to(b[None, :, :], closest.shape)
        c_bcast = np.broadcast_to(c[None, :, :], closest.shape)
        ab_bcast = np.broadcast_to(ab[None, :, :], closest.shape)
        ac_bcast = np.broadcast_to(ac[None, :, :], closest.shape)
        bc_bcast = np.broadcast_to((c - b)[None, :, :], closest.shape)

        closest[mask_a] = a_bcast[mask_a]

        mask_b = (~mask_a) & (d3 >= 0.0) & (d4 <= d3)
        bary_u[mask_b] = 0.0
        bary_v[mask_b] = 1.0
        bary_w[mask_b] = 0.0
        closest[mask_b] = b_bcast[mask_b]

        edge_ab = (~mask_a) & (~mask_b) & (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
        edge_ab_t = d1 / np.where((d1 - d3) == 0.0, 1.0, d1 - d3)
        bary_u[edge_ab] = 1.0 - edge_ab_t[edge_ab]
        bary_v[edge_ab] = edge_ab_t[edge_ab]
        bary_w[edge_ab] = 0.0
        closest[edge_ab] = (a_bcast + edge_ab_t[:, :, None] * ab_bcast)[edge_ab]

        mask_c = (
            (~mask_a)
            & (~mask_b)
            & (~edge_ab)
            & (d6 >= 0.0)
            & (d5 <= d6)
        )
        bary_u[mask_c] = 0.0
        bary_v[mask_c] = 0.0
        bary_w[mask_c] = 1.0
        closest[mask_c] = c_bcast[mask_c]

        edge_ac = (
            (~mask_a)
            & (~mask_b)
            & (~edge_ab)
            & (~mask_c)
            & (vb <= 0.0)
            & (d2 >= 0.0)
            & (d6 <= 0.0)
        )
        edge_ac_t = d2 / np.where((d2 - d6) == 0.0, 1.0, d2 - d6)
        bary_u[edge_ac] = 1.0 - edge_ac_t[edge_ac]
        bary_v[edge_ac] = 0.0
        bary_w[edge_ac] = edge_ac_t[edge_ac]
        closest[edge_ac] = (a_bcast + edge_ac_t[:, :, None] * ac_bcast)[edge_ac]

        edge_bc = (
            (~mask_a)
            & (~mask_b)
            & (~edge_ab)
            & (~mask_c)
            & (~edge_ac)
            & (va <= 0.0)
            & ((d4 - d3) >= 0.0)
            & ((d5 - d6) >= 0.0)
        )
        edge_bc_denom = (d4 - d3) + (d5 - d6)
        edge_bc_t = (d4 - d3) / np.where(edge_bc_denom == 0.0, 1.0, edge_bc_denom)
        bary_u[edge_bc] = 0.0
        bary_v[edge_bc] = 1.0 - edge_bc_t[edge_bc]
        bary_w[edge_bc] = edge_bc_t[edge_bc]
        closest[edge_bc] = (b_bcast + edge_bc_t[:, :, None] * bc_bcast)[edge_bc]

        dist2 = np.sum((p - closest) ** 2, axis=2)
        best = np.argmin(dist2, axis=1)
        rows = np.arange(stop - start)
        all_points[start:stop] = closest[rows, best]
        all_faces[start:stop] = best
        all_bary[start:stop] = np.column_stack(
            [bary_u[rows, best], bary_v[rows, best], bary_w[rows, best]]
        )
        all_dist2[start:stop] = dist2[rows, best]

    return all_points, all_faces, all_bary, np.sqrt(np.maximum(all_dist2, 0.0))
