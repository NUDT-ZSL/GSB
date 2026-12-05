"""Requirement-5 triangle-vs-triangle penetration detection.

Adjacent triangle pairs that share a fold line (hence its two endpoints) or
any single vertex are excluded before testing.  Every remaining intersecting
pair is reported with the two triangle identifiers and a deterministic
penetration depth (the smaller one-sided plane-straddle push distance along
the two triangle normals), plus the chord length of the crossing.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any

import numpy as np

from .kinematics import FoldPose
from .topology import Topology


def _triangle_normal(triangle: np.ndarray) -> tuple[np.ndarray, float]:
    edge1 = triangle[1] - triangle[0]
    edge2 = triangle[2] - triangle[0]
    normal = np.cross(edge1, edge2)
    norm = float(np.linalg.norm(normal))
    if norm < 1e-14:
        return normal, 0.0
    return normal / norm, norm


def segment_triangle_hit(
    p0: np.ndarray,
    p1: np.ndarray,
    triangle: np.ndarray,
    eps: float = 1e-9,
) -> tuple[bool, np.ndarray | None, float]:
    """Möller-Trumbore segment/ray vs triangle; returns (hit, point, t)."""
    direction = p1 - p0
    edge1 = triangle[1] - triangle[0]
    edge2 = triangle[2] - triangle[0]
    pvec = np.cross(direction, edge2)
    determinant = float(np.dot(edge1, pvec))
    scale = max(1.0, float(np.linalg.norm(edge1) * np.linalg.norm(edge2)))
    if abs(determinant) <= eps * scale * 1e-9:
        return False, None, 0.0
    inv_det = 1.0 / determinant
    tvec = p0 - triangle[0]
    u = float(np.dot(tvec, pvec)) * inv_det
    if u < -eps or u > 1.0 + eps:
        return False, None, 0.0
    qvec = np.cross(tvec, edge1)
    v = float(np.dot(direction, qvec)) * inv_det
    if v < -eps or u + v > 1.0 + eps:
        return False, None, 0.0
    t = float(np.dot(edge2, qvec)) * inv_det
    if t < -eps or t > 1.0 + eps:
        return False, None, 0.0
    t_clamped = min(1.0, max(0.0, t))
    point = p0 + t_clamped * direction
    return True, point, t_clamped


def _point_in_triangle_2d(point: np.ndarray, tri: np.ndarray, eps: float = 1e-9) -> bool:
    def sign(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
        return (a[0] - c[0]) * (b[1] - c[1]) - (b[0] - c[0]) * (a[1] - c[1])

    d1 = sign(point, tri[0], tri[1])
    d2 = sign(point, tri[1], tri[2])
    d3 = sign(point, tri[2], tri[0])
    has_negative = (d1 < -eps) or (d2 < -eps) or (d3 < -eps)
    has_positive = (d1 > eps) or (d2 > eps) or (d3 > eps)
    return not (has_negative and has_positive)


def _segments_intersect_2d(a0: np.ndarray, a1: np.ndarray, b0: np.ndarray, b1: np.ndarray) -> bool:
    def cross(o: np.ndarray, p: np.ndarray, q: np.ndarray) -> float:
        return float((p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0]))

    c1 = cross(a0, a1, b0)
    c2 = cross(a0, a1, b1)
    c3 = cross(b0, b1, a0)
    c4 = cross(b0, b1, a1)
    if c1 == 0 and _on_segment(a0, a1, b0):
        return True
    if c2 == 0 and _on_segment(a0, a1, b1):
        return True
    if c3 == 0 and _on_segment(b0, b1, a0):
        return True
    if c4 == 0 and _on_segment(b0, b1, a1):
        return True
    return (c1 * c2 < 0) and (c3 * c4 < 0)


def _on_segment(a: np.ndarray, b: np.ndarray, p: np.ndarray) -> bool:
    return (
        min(a[0], b[0]) - 1e-9 <= p[0] <= max(a[0], b[0]) + 1e-9
        and min(a[1], b[1]) - 1e-9 <= p[1] <= max(a[1], b[1]) + 1e-9
    )


def _coplanar_overlap(tri1: np.ndarray, tri2: np.ndarray, normal: np.ndarray) -> bool:
    axis = int(np.argmax(np.abs(normal)))
    keep = [i for i in range(3) if i != axis]
    a = tri1[:, keep]
    b = tri2[:, keep]
    for i in range(3):
        for j in range(3):
            if _segments_intersect_2d(a[i], a[(i + 1) % 3], b[j], b[(j + 1) % 3]):
                return True
    for point in a:
        if _point_in_triangle_2d(point, b):
            return True
    for point in b:
        if _point_in_triangle_2d(point, a):
            return True
    return False


def penetration_depth(tri1: np.ndarray, tri2: np.ndarray) -> tuple[float, float, float, str]:
    """Return (depth, depth_along_n1, depth_along_n2, kind)."""
    n1, norm1 = _triangle_normal(tri1)
    n2, norm2 = _triangle_normal(tri2)
    if norm1 < 1e-14 or norm2 < 1e-14:
        return 0.0, 0.0, 0.0, "degenerate"

    def straddle_depth(normal: np.ndarray, plane_point: np.ndarray, other: np.ndarray) -> float:
        distances = np.array([float(np.dot(normal, vertex - plane_point)) for vertex in other])
        positive = float(distances.max())
        negative = float(-distances.min())
        if positive > 1e-9 and negative > 1e-9:
            return min(positive, negative)
        return 0.0

    depth_n1 = straddle_depth(n1, tri1[0], tri2)
    depth_n2 = straddle_depth(n2, tri2[0], tri1)
    if abs(float(np.dot(n1, n2))) > 1.0 - 1e-7:
        if _coplanar_overlap(tri1, tri2, n1):
            return 0.0, depth_n1, depth_n2, "coplanar_overlap"
        return 0.0, depth_n1, depth_n2, "parallel_no_overlap"
    return min(depth_n1, depth_n2), depth_n1, depth_n2, "crossing"


def triangles_intersect(
    tri1: np.ndarray, tri2: np.ndarray, eps: float = 1e-9
) -> tuple[bool, list[np.ndarray], str]:
    hit_points: list[np.ndarray] = []
    for i in range(3):
        hit, point, _ = segment_triangle_hit(
            tri1[i], tri1[(i + 1) % 3], tri2, eps=eps
        )
        if hit and point is not None:
            hit_points.append(point)
    for j in range(3):
        hit, point, _ = segment_triangle_hit(
            tri2[j], tri2[(j + 1) % 3], tri1, eps=eps
        )
        if hit and point is not None:
            hit_points.append(point)
    if hit_points:
        return True, hit_points, "edge_pierce"
    n1, norm1 = _triangle_normal(tri1)
    if norm1 > 1e-14:
        n2, norm2 = _triangle_normal(tri2)
        if norm2 > 1e-14 and abs(float(np.dot(n1, n2))) > 1.0 - 1e-7:
            if _coplanar_overlap(tri1, tri2, n1):
                return True, [], "coplanar_overlap"
    return False, [], "none"


def _chord_length(points: list[np.ndarray]) -> float:
    best = 0.0
    for a, b in combinations(points, 2):
        best = max(best, float(np.linalg.norm(a - b)))
    return best


def detect_intersections(
    topology: Topology,
    pose: FoldPose,
    *,
    eps_mm: float = 1e-9,
) -> dict[str, Any]:
    facet_vertex_sets = [
        {str(v) for v in facet["vertices"]} for facet in topology.dataset["facets"]
    ]
    intersections: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []

    for i, j in combinations(range(len(topology.facet_ids)), 2):
        fid_i = topology.facet_ids[i]
        fid_j = topology.facet_ids[j]
        shared = facet_vertex_sets[i] & facet_vertex_sets[j]
        if shared:
            shared_folds = [
                joint.fold_id
                for joint in topology.folds
                if {joint.parent_index, joint.child_index} == {i, j}
            ]
            excluded.append(
                {
                    "triangle_a": fid_i,
                    "triangle_b": fid_j,
                    "excluded_reason": "shared_fold_line" if shared_folds else "shared_vertex",
                    "shared_vertex_ids": sorted(shared),
                    "shared_fold_line_ids": shared_folds,
                }
            )
            continue

        tri_i = pose.facet_triangle(fid_i)
        tri_j = pose.facet_triangle(fid_j)
        hit, hit_points, kind = triangles_intersect(tri_i, tri_j, eps=eps_mm)
        if not hit:
            continue
        depth, depth_n1, depth_n2, depth_kind = penetration_depth(tri_i, tri_j)
        pair_id = f"{fid_i}__{fid_j}"
        intersections.append(
            {
                "pair_id": pair_id,
                "triangle_a": fid_i,
                "triangle_b": fid_j,
                "facet_a": fid_i,
                "facet_b": fid_j,
                "intersection_kind": kind,
                "depth_kind": depth_kind,
                "penetration_depth_mm": float(depth),
                "depth_along_triangle_a_normal_mm": float(depth_n1),
                "depth_along_triangle_b_normal_mm": float(depth_n2),
                "crossing_chord_length_mm": _chord_length(hit_points),
                "pierce_point_count": len(hit_points),
            }
        )

    intersections.sort(key=lambda item: (-item["penetration_depth_mm"], item["pair_id"]))
    return {
        "ok": len(intersections) == 0,
        "triangle_pair_count_checked": len(list(combinations(range(len(topology.facet_ids)), 2))),
        "adjacent_pair_count_excluded": len(excluded),
        "intersection_count": len(intersections),
        "intersections": intersections,
        "excluded_adjacent_pairs": excluded,
    }
