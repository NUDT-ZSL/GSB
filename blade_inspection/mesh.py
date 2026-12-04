from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Projection:
    position: np.ndarray
    distance: float
    triangle_index: int
    barycentric: np.ndarray
    normal: np.ndarray
    projected: bool


def _normalize(values: np.ndarray, fallback: np.ndarray | None = None) -> np.ndarray:
    norms = np.linalg.norm(values, axis=-1, keepdims=True)
    safe = np.where(norms > 1e-12, norms, 1.0)
    result = values / safe
    if fallback is not None:
        bad = norms[..., 0] <= 1e-12
        if np.any(bad):
            result = np.array(result, copy=True)
            result[bad] = fallback if fallback.ndim == 1 else fallback[bad]
    return result


class TriangleMesh:
    def __init__(
        self,
        vertices: np.ndarray,
        triangles: np.ndarray,
        cylinder_spec: dict | None = None,
    ):
        self.vertices = np.asarray(vertices, dtype=float)
        self.triangles = np.asarray(triangles, dtype=int)
        self.cylinder_spec = cylinder_spec
        self.a = self.vertices[self.triangles[:, 0]]
        self.b = self.vertices[self.triangles[:, 1]]
        self.c = self.vertices[self.triangles[:, 2]]
        self.ab = self.b - self.a
        self.ac = self.c - self.a
        self.triangle_normals = np.cross(self.ab, self.ac)
        self.triangle_normals = _normalize(
            self.triangle_normals, np.array([0.0, 0.0, 1.0])
        )
        self.vertex_normals = self._compute_vertex_normals()
        mins = np.min(self.vertices, axis=0)
        maxs = np.max(self.vertices, axis=0)
        self.bounds = (mins, maxs)
        self.diagonal = float(np.linalg.norm(maxs - mins))

    def _compute_vertex_normals(self) -> np.ndarray:
        raw = np.zeros_like(self.vertices)
        normals = np.cross(self.ab, self.ac)
        for corner in range(3):
            ids = self.triangles[:, corner]
            np.add.at(raw, ids, normals)
        return _normalize(raw, np.array([0.0, 0.0, 1.0]))

    def closest_point(self, point: np.ndarray) -> Projection:
        q = np.asarray(point, dtype=float)
        if self.cylinder_spec is not None:
            radius = float(self.cylinder_spec["radius"])
            lo, hi = (float(v) for v in self.cylinder_spec["cylinder_range"])
            if lo <= q[0] <= hi and q[2] >= 0.0:
                radial = float(np.linalg.norm(q[1:3]))
                if radial > 1e-12:
                    position = np.array(
                        [q[0], q[1] / radial * radius, q[2] / radial * radius],
                        dtype=float,
                    )
                    normal = np.array([0.0, q[1] / radial, q[2] / radial], dtype=float)
                    return Projection(
                        position=position,
                        distance=float(np.linalg.norm(position - q)),
                        triangle_index=-1,
                        barycentric=np.array([0.0, 0.0, 0.0], dtype=float),
                        normal=normal,
                        projected=True,
                    )
        a, b, c = self.a, self.b, self.c
        ab, ac = self.ab, self.ac
        ap = q - a
        d1 = np.sum(ab * ap, axis=1)
        d2 = np.sum(ac * ap, axis=1)
        bp = q - b
        d3 = np.sum(ab * bp, axis=1)
        d4 = np.sum(ac * bp, axis=1)
        cp = q - c
        d5 = np.sum(ab * cp, axis=1)
        d6 = np.sum(ac * cp, axis=1)

        count = len(self.triangles)
        candidates = np.full((count, 3), np.nan, dtype=float)
        bary = np.full((count, 3), np.nan, dtype=float)
        assigned = np.zeros(count, dtype=bool)

        mask = (d1 <= 0.0) & (d2 <= 0.0)
        candidates[mask] = a[mask]
        bary[mask] = (1.0, 0.0, 0.0)
        assigned |= mask

        mask = (~assigned) & (d3 >= 0.0) & (d4 <= d3)
        candidates[mask] = b[mask]
        bary[mask] = (0.0, 1.0, 0.0)
        assigned |= mask

        vc = d1 * d4 - d3 * d2
        mask = (~assigned) & (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
        denominator = d1 - d3
        t = np.divide(d1, denominator, out=np.zeros_like(d1), where=np.abs(denominator) > 1e-15)
        candidates[mask] = a[mask] + ab[mask] * t[mask, None]
        bary[mask] = np.stack((1.0 - t[mask], t[mask], np.zeros(np.sum(mask))), axis=1)
        assigned |= mask

        mask = (~assigned) & (d6 >= 0.0) & (d5 <= d6)
        candidates[mask] = c[mask]
        bary[mask] = (0.0, 0.0, 1.0)
        assigned |= mask

        vb = d5 * d2 - d1 * d6
        mask = (~assigned) & (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
        denominator = d2 - d6
        t = np.divide(d2, denominator, out=np.zeros_like(d2), where=np.abs(denominator) > 1e-15)
        candidates[mask] = a[mask] + ac[mask] * t[mask, None]
        bary[mask] = np.stack((1.0 - t[mask], np.zeros(np.sum(mask)), t[mask]), axis=1)
        assigned |= mask

        va = d3 * d6 - d5 * d4
        denominator = (d4 - d3) + (d5 - d6)
        mask = (
            (~assigned)
            & (va <= 0.0)
            & ((d4 - d3) >= 0.0)
            & ((d5 - d6) >= 0.0)
        )
        t = np.divide(
            d4 - d3,
            denominator,
            out=np.zeros_like(denominator),
            where=np.abs(denominator) > 1e-15,
        )
        candidates[mask] = b[mask] + (c[mask] - b[mask]) * t[mask, None]
        bary[mask] = np.stack((np.zeros(np.sum(mask)), 1.0 - t[mask], t[mask]), axis=1)
        assigned |= mask

        mask = ~assigned
        denominator = 1.0 / (va + vb + vc)
        v = vb * denominator
        w = vc * denominator
        candidates[mask] = (
            a[mask]
            + ab[mask] * v[mask, None]
            + ac[mask] * w[mask, None]
        )
        bary[mask] = np.stack((1.0 - v[mask] - w[mask], v[mask], w[mask]), axis=1)

        deltas = candidates - q
        squared = np.sum(deltas * deltas, axis=1)
        best = int(np.argmin(squared))
        barycentric = np.clip(bary[best], 0.0, 1.0)
        total = float(np.sum(barycentric))
        if total <= 1e-15:
            barycentric = np.array([1.0, 0.0, 0.0], dtype=float)
        else:
            barycentric = barycentric / total
        normal = (
            barycentric[0] * self.vertex_normals[self.triangles[best, 0]]
            + barycentric[1] * self.vertex_normals[self.triangles[best, 1]]
            + barycentric[2] * self.vertex_normals[self.triangles[best, 2]]
        )
        normal_norm = float(np.linalg.norm(normal))
        if normal_norm <= 1e-12:
            normal = self.triangle_normals[best]
        else:
            normal = normal / normal_norm
        return Projection(
            position=candidates[best],
            distance=float(np.sqrt(squared[best])),
            triangle_index=best,
            barycentric=barycentric,
            normal=normal,
            projected=True,
        )

    def project_if_close(self, point: np.ndarray, tolerance: float) -> Projection:
        result = self.closest_point(point)
        result.projected = result.distance <= tolerance
        return result
