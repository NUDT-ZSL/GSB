"""Sphere-union isosurface reconstruction with marching tetrahedra.

The implementation intentionally depends only on NumPy.  The scalar field is
f(x) = min_i(||x-c_i|| - r_i), so the zero level set is the boundary of the
union of the input spheres.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .errors import ProjectError


TETRAHEDRA = (
    (0, 5, 1, 6),
    (0, 1, 2, 6),
    (0, 2, 3, 6),
    (0, 3, 7, 6),
    (0, 7, 4, 6),
    (0, 4, 5, 6),
)

CUBE_CORNERS = np.array(
    [
        [0, 0, 0],
        [1, 0, 0],
        [1, 1, 0],
        [0, 1, 0],
        [0, 0, 1],
        [1, 0, 1],
        [1, 1, 1],
        [0, 1, 1],
    ],
    dtype=float,
)


@dataclass(frozen=True)
class Sphere:
    center: np.ndarray
    radius: float


def _sphere_intersection_volume(r1: float, r2: float, d: float) -> float:
    if d >= r1 + r2 - 1e-12:
        return 0.0
    if d <= abs(r1 - r2) + 1e-12:
        r = min(r1, r2)
        return 4.0 / 3.0 * math.pi * r**3
    numerator = math.pi * (r1 + r2 - d) ** 2 * (
        d * d + 2.0 * d * (r1 + r2) - 3.0 * (r1 - r2) ** 2
    )
    return numerator / (12.0 * d)


def _triple_overlap_present(spheres: Sequence[Sphere]) -> bool:
    """Conservative check used to decide if pair inclusion-exclusion is exact."""
    n = len(spheres)
    if n < 3:
        return False
    # Sample a deterministic lattice around each triple's common bounding box.
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                group = (spheres[i], spheres[j], spheres[k])
                lo = np.maximum.reduce([s.center - s.radius for s in group])
                hi = np.minimum.reduce([s.center + s.radius for s in group])
                if np.any(hi <= lo):
                    continue
                axes = []
                for axis in range(3):
                    count = 7
                    axes.append(np.linspace(lo[axis], hi[axis], count))
                xx, yy, zz = np.meshgrid(*axes, indexing="ij")
                pts = np.stack([xx.ravel(), yy.ravel(), zz.ravel()], axis=1)
                inside = np.ones(len(pts), dtype=bool)
                for s in group:
                    inside &= np.linalg.norm(pts - s.center, axis=1) <= s.radius + 1e-10
                if np.any(inside):
                    return True
    return False


def union_volume_analytic(spheres: Sequence[Sphere]) -> tuple[float, str]:
    """Return (volume, method).

    Pairwise inclusion-exclusion is exact for the generated projects, whose
    sphere chains have no triple intersection.  A deterministic fine voxel
    estimate is used as a safe fallback for arbitrary inputs.
    """
    if _triple_overlap_present(spheres):
        return union_volume_voxel(spheres, 0.035), "voxel-fallback-0.035"
    total = sum(4.0 / 3.0 * math.pi * s.radius**3 for s in spheres)
    for i in range(len(spheres)):
        for j in range(i + 1, len(spheres)):
            d = float(np.linalg.norm(spheres[i].center - spheres[j].center))
            total -= _sphere_intersection_volume(spheres[i].radius, spheres[j].radius, d)
    return max(0.0, total), "pair-inclusion-exclusion"


def union_volume_voxel(spheres: Sequence[Sphere], step: float) -> float:
    lo = np.min([s.center - s.radius for s in spheres], axis=0)
    hi = np.max([s.center + s.radius for s in spheres], axis=0)
    dims = np.maximum(1, np.ceil((hi - lo) / step).astype(int))
    counts = dims + 1
    if int(np.prod(counts)) > 6_000_000:
        scale = (int(np.prod(counts)) / 6_000_000) ** (1.0 / 3.0)
        step *= scale
        dims = np.maximum(1, np.ceil((hi - lo) / step).astype(int))
        counts = dims + 1
    axes = [lo[a] + np.arange(counts[a]) * step for a in range(3)]
    xx, yy, zz = np.meshgrid(*axes, indexing="ij")
    pts = np.stack([xx.ravel(), yy.ravel(), zz.ravel()], axis=1)
    inside = np.zeros(len(pts), dtype=bool)
    for s in spheres:
        inside |= np.linalg.norm(pts - s.center, axis=1) <= s.radius
    return float(np.count_nonzero(inside) * step**3)


def _build_scalar_grid(
    spheres: Sequence[Sphere], step: float
) -> tuple[np.ndarray, np.ndarray, tuple[int, int, int]]:
    lo = np.min([s.center - s.radius for s in spheres], axis=0) - step
    hi = np.max([s.center + s.radius for s in spheres], axis=0) + step
    dims = np.maximum(2, np.ceil((hi - lo) / step).astype(int) + 1)
    axes = [lo[a] + np.arange(dims[a]) * step for a in range(3)]
    xx, yy, zz = np.meshgrid(*axes, indexing="ij")
    field = np.full(xx.shape, np.inf, dtype=float)
    for s in spheres:
        dist = np.sqrt(
            (xx - s.center[0]) ** 2 + (yy - s.center[1]) ** 2 + (zz - s.center[2]) ** 2
        )
        field = np.minimum(field, dist - s.radius)
    return field, np.stack([xx, yy, zz], axis=-1), (int(dims[0]), int(dims[1]), int(dims[2]))


def _interpolate(p0: np.ndarray, p1: np.ndarray, v0: float, v1: float) -> np.ndarray:
    denom = v0 - v1
    if abs(denom) <= 1e-15:
        t = 0.5
    else:
        t = v0 / denom
    t = min(1.0, max(0.0, t))
    return p0 + (p1 - p0) * t


def _gradient(point: np.ndarray, spheres: Sequence[Sphere]) -> np.ndarray:
    best_delta = float("inf")
    best_dir = np.array([0.0, 1.0, 0.0])
    for s in spheres:
        delta = point - s.center
        norm = float(np.linalg.norm(delta))
        f = norm - s.radius
        if f < best_delta:
            best_delta = f
            if norm > 1e-12:
                best_dir = delta / norm
            else:
                best_dir = np.array([0.0, 1.0, 0.0])
    return best_dir


def _add_triangle(
    vertices: list[np.ndarray],
    faces: list[tuple[int, int, int]],
    key_to_index: dict[tuple[float, float, float], int],
    points: list[np.ndarray],
    spheres: Sequence[Sphere],
) -> None:
    if len(points) != 3:
        return
    centroid = (points[0] + points[1] + points[2]) / 3.0
    normal = np.cross(points[1] - points[0], points[2] - points[0])
    if np.linalg.norm(normal) <= 1e-14:
        return
    if float(np.dot(normal, _gradient(centroid, spheres))) < 0.0:
        points = [points[0], points[2], points[1]]
    indices = []
    for p in points:
        key = tuple(float(round(float(c), 9)) for c in p)
        idx = key_to_index.get(key)
        if idx is None:
            idx = len(vertices)
            key_to_index[key] = idx
            vertices.append(p)
        indices.append(idx)
    if len(set(indices)) == 3:
        faces.append((indices[0], indices[1], indices[2]))


def _order_polygon_points(points: list[np.ndarray]) -> list[np.ndarray]:
    """Order coplanar-ish crossing points around their centroid."""
    if len(points) < 3:
        return points
    centroid = sum(points) / len(points)
    normal = np.zeros(3)
    best_norm = 0.0
    for i, left in enumerate(points):
        for right in points[i + 1 :]:
            candidate = np.cross(left - centroid, right - centroid)
            candidate_norm = float(np.linalg.norm(candidate))
            if candidate_norm > best_norm:
                best_norm = candidate_norm
                normal = candidate
    norm = float(np.linalg.norm(normal))
    if norm <= 1e-14:
        normal = np.array([0.0, 0.0, 1.0])
    else:
        normal /= norm
    axis = int(np.argmax(np.abs(normal)))
    u = np.zeros(3)
    u[(axis + 1) % 3] = 1.0
    u = u - normal * float(np.dot(u, normal))
    u /= np.linalg.norm(u)
    v = np.cross(normal, u)
    ordered = sorted(
        points,
        key=lambda p: math.atan2(float(np.dot(p - centroid, v)), float(np.dot(p - centroid, u))),
    )
    return ordered


def _marching_tetrahedra(
    spheres: Sequence[Sphere], step: float
) -> tuple[np.ndarray, np.ndarray]:
    field, points, dims = _build_scalar_grid(spheres, step)
    nx, ny, nz = dims
    vertices: list[np.ndarray] = []
    faces: list[tuple[int, int, int]] = []
    key_to_index: dict[tuple[float, float, float], int] = {}

    for i in range(nx - 1):
        for j in range(ny - 1):
            for k in range(nz - 1):
                vals = np.array(
                    [
                        field[i, j, k],
                        field[i + 1, j, k],
                        field[i + 1, j + 1, k],
                        field[i, j + 1, k],
                        field[i, j, k + 1],
                        field[i + 1, j, k + 1],
                        field[i + 1, j + 1, k + 1],
                        field[i, j + 1, k + 1],
                    ],
                    dtype=float,
                )
                inside = vals < 0.0
                if np.all(inside) or np.all(~inside):
                    continue
                base = points[i, j, k]
                corner_points = [
                    base + CUBE_CORNERS[c] * np.array([step, step, step]) for c in range(8)
                ]
                for tet in TETRAHEDRA:
                    tv = [vals[t] for t in tet]
                    ti = [inside[t] for t in tet]
                    n_in = sum(ti)
                    if n_in == 0 or n_in == 4:
                        continue
                    tp = [corner_points[t] for t in tet]
                    edges: list[tuple[np.ndarray, float]] = []
                    for a in range(4):
                        for b in range(a + 1, 4):
                            if ti[a] != ti[b]:
                                edges.append(
                                    (
                                        _interpolate(tp[a], tp[b], float(tv[a]), float(tv[b])),
                                        float(tv[a]),
                                    )
                                )
                    if n_in == 1 or n_in == 3:
                        if len(edges) >= 3:
                            _add_triangle(
                                vertices,
                                faces,
                                key_to_index,
                                [edges[0][0], edges[1][0], edges[2][0]],
                                spheres,
                            )
                    elif n_in == 2:
                        # Four crossings form a quad; order them before splitting so
                        # adjacent tetrahedra share exactly the same boundary edges.
                        if len(edges) == 4:
                            p0, p1, p2, p3 = _order_polygon_points([e[0] for e in edges])
                            d02 = np.linalg.norm(p0 - p2)
                            d13 = np.linalg.norm(p1 - p3)
                            if d02 <= d13:
                                quads = ([p0, p1, p2], [p0, p2, p3])
                            else:
                                quads = ([p0, p1, p3], [p1, p2, p3])
                            for tri in quads:
                                _add_triangle(vertices, faces, key_to_index, tri, spheres)

    if not vertices:
        raise ProjectError(
            "GSB-E320",
            "/pieces",
            f"isosurface reconstruction produced no vertices at step {step}",
        )
    return np.array(vertices, dtype=float), np.array(faces, dtype=int)


def mesh_volume(vertices: np.ndarray, faces: np.ndarray) -> float:
    if len(faces) == 0:
        return 0.0
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    signed = np.einsum("ij,ij->i", v0, np.cross(v1, v2)) / 6.0
    return float(np.sum(signed))


def _tolerance(spheres: Sequence[Sphere], step: float, union_volume: float) -> dict:
    radii = [s.radius for s in spheres]
    surface = 4.0 * math.pi * sum(r * r for r in radii)
    relative = 0.04
    spatial_coefficient = 0.75
    spatial = spatial_coefficient * surface * step * step
    value = relative * union_volume + spatial
    return {
        "formula": "0.04*V_union + 0.75*A_spheres*h^2",
        "relative": relative,
        "spatial_coefficient": spatial_coefficient,
        "sampling_step": float(step),
        "radius_min": float(min(radii)),
        "radius_max": float(max(radii)),
        "radius_mean": float(sum(radii) / len(radii)),
        "surface_area_sum": float(surface),
        "relative_term": float(relative * union_volume),
        "spatial_term": float(spatial),
        "value": float(value),
    }


def build_piece_mesh(piece: dict, location: str = "/pieces") -> dict:
    piece_id = piece.get("id")
    spheres: list[Sphere] = []
    for index, sphere in enumerate(piece.get("spheres", [])):
        loc = f"{location}/{index}"
        if not isinstance(sphere, dict):
            raise ProjectError("GSB-E122", loc, "sphere must be an object")
        center = sphere.get("center")
        radius = sphere.get("radius")
        if (
            not isinstance(center, (list, tuple))
            or len(center) != 3
            or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in center)
        ):
            raise ProjectError("GSB-E122", f"{loc}/center", "expected three finite coordinates")
        if not isinstance(radius, (int, float)) or not math.isfinite(radius) or radius <= 0:
            raise ProjectError("GSB-E123", f"{loc}/radius", "radius must be a positive finite number")
        spheres.append(Sphere(np.array(center, dtype=float), float(radius)))
    if not spheres:
        raise ProjectError("GSB-E121", location, "piece must contain at least one sphere")
    step = float(piece.get("mesh_step", 0.16))
    if not math.isfinite(step) or step <= 0:
        raise ProjectError("GSB-E124", f"{location}/mesh_step", "mesh_step must be positive")

    vertices, faces = _marching_tetrahedra(spheres, step)
    raw_volume = mesh_volume(vertices, faces)
    if raw_volume < 0:
        faces = faces[:, ::-1]
        raw_volume = -raw_volume
    union_volume, method = union_volume_analytic(spheres)
    tol = _tolerance(spheres, step, union_volume)
    error = abs(raw_volume - union_volume)
    within = error <= tol["value"]
    for _attempt in range(3):
        if within:
            break
        # Re-sample more finely so the explicit tolerance is honored.
        finer = max(step * 0.5, 0.03)
        if finer >= step:
            break
        vertices, faces = _marching_tetrahedra(spheres, finer)
        raw_volume = mesh_volume(vertices, faces)
        if raw_volume < 0:
            faces = faces[:, ::-1]
            raw_volume = -raw_volume
        step = finer
        tol = _tolerance(spheres, step, union_volume)
        error = abs(raw_volume - union_volume)
        within = error <= tol["value"]

    aabb_min = vertices.min(axis=0)
    aabb_max = vertices.max(axis=0)
    return {
        "piece_id": piece_id,
        "vertices": vertices.tolist(),
        "faces": faces.astype(int).tolist(),
        "vertex_count": int(len(vertices)),
        "face_count": int(len(faces)),
        "aabb": {
            "min": aabb_min.tolist(),
            "max": aabb_max.tolist(),
            "size": (aabb_max - aabb_min).tolist(),
        },
        "volume": float(raw_volume),
        "union_volume": float(union_volume),
        "union_volume_method": method,
        "volume_error": float(error),
        "volume_tolerance": tol,
        "volume_within_tolerance": bool(within),
        "sampling_step": float(step),
        "sphere_count": len(spheres),
    }
