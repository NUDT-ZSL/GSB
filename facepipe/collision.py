"""Uniform-grid spatial indexing and triangle-level self-intersection detection."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np


@dataclass
class Intersection:
    frame: int
    tri_a: int
    tri_b: int
    regions: tuple[str, str]
    depth: float
    status: str
    point: tuple[float, float, float]

    @property
    def pair(self) -> tuple[int, int]:
        return (self.tri_a, self.tri_b)

    def as_dict(self) -> dict[str, Any]:
        return {
            "frame": self.frame,
            "triangle_pair": [self.tri_a, self.tri_b],
            "regions": list(self.regions),
            "status": self.status,
            "penetration_depth": round(float(self.depth), 8),
            "point": [round(float(value), 8) for value in self.point],
        }


def _triangle_aabb(triangle: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return np.min(triangle, axis=0), np.max(triangle, axis=0)


def _interval_overlap(a_min: float, a_max: float, b_min: float, b_max: float, tolerance: float) -> bool:
    return not (a_max < b_min - tolerance or b_max < a_min - tolerance)


def _point_in_triangle(point: np.ndarray, triangle: np.ndarray, tolerance: float = 1e-8) -> bool:
    v0 = triangle[1] - triangle[0]
    v1 = triangle[2] - triangle[0]
    v2 = point - triangle[0]
    d00 = float(np.dot(v0, v0))
    d01 = float(np.dot(v0, v1))
    d11 = float(np.dot(v1, v1))
    d20 = float(np.dot(v2, v0))
    d21 = float(np.dot(v2, v1))
    denominator = d00 * d11 - d01 * d01
    if abs(denominator) < 1e-18:
        return False
    u = (d11 * d20 - d01 * d21) / denominator
    v = (d00 * d21 - d01 * d20) / denominator
    return u >= -tolerance and v >= -tolerance and u + v <= 1.0 + tolerance


def _point_in_triangle_projected(
    point: np.ndarray,
    triangle: np.ndarray,
    normal: np.ndarray,
    tolerance: float,
) -> bool:
    distance = float(np.dot(point - triangle[0], normal))
    projected = point - distance * normal
    return _point_in_triangle(projected, triangle, tolerance=tolerance)


def _coplanar_triangle_overlap(
    a: np.ndarray,
    b: np.ndarray,
    normal: np.ndarray,
    tolerance: float,
) -> bool:
    # A 2D separating-axis test in a stable basis on the common plane.
    helper = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    if abs(float(np.dot(helper, normal))) > 0.9:
        helper = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    u = np.cross(normal, helper)
    u_norm = float(np.linalg.norm(u))
    if u_norm <= 1e-14:
        return False
    u = u / u_norm
    v = np.cross(normal, u)
    a2 = np.column_stack([a @ u, a @ v])
    b2 = np.column_stack([b @ u, b @ v])
    for tri in (a2, b2):
        for index in range(3):
            edge = tri[(index + 1) % 3] - tri[index]
            axis = np.array([-edge[1], edge[0]])
            axis_norm = float(np.linalg.norm(axis))
            if axis_norm <= 1e-14:
                continue
            axis = axis / axis_norm
            a_values = a2 @ axis
            b_values = b2 @ axis
            if not _interval_overlap(
                float(a_values.min()),
                float(a_values.max()),
                float(b_values.min()),
                float(b_values.max()),
                tolerance,
            ):
                return False
    return True


def triangles_intersect(
    a: np.ndarray,
    b: np.ndarray,
    *,
    tolerance: float = 1e-8,
) -> bool:
    """Separating-axis triangle/triangle test (including the coplanar case)."""
    edges_a = np.roll(a, -1, axis=0) - a
    edges_b = np.roll(b, -1, axis=0) - b
    normal_a = np.cross(edges_a[0], edges_a[1])
    normal_b = np.cross(edges_b[0], edges_b[1])
    norm_a = float(np.linalg.norm(normal_a))
    norm_b = float(np.linalg.norm(normal_b))
    if norm_a <= 1e-18 or norm_b <= 1e-18:
        return False
    unit_a = normal_a / norm_a
    unit_b = normal_b / norm_b

    for normal in (unit_a, unit_b):
        a_values = a @ normal
        b_values = b @ normal
        if not _interval_overlap(
            float(a_values.min()),
            float(a_values.max()),
            float(b_values.min()),
            float(b_values.max()),
            tolerance,
        ):
            return False

    for edge_a in edges_a:
        for edge_b in edges_b:
            axis = np.cross(edge_a, edge_b)
            axis_norm = float(np.linalg.norm(axis))
            if axis_norm <= 1e-14:
                continue
            axis = axis / axis_norm
            a_values = a @ axis
            b_values = b @ axis
            if not _interval_overlap(
                float(a_values.min()),
                float(a_values.max()),
                float(b_values.min()),
                float(b_values.max()),
                tolerance,
            ):
                return False

    distances_b = np.abs((b - a[0]) @ unit_a)
    distances_a = np.abs((a - b[0]) @ unit_b)
    if float(np.max(distances_b)) <= tolerance and float(np.max(distances_a)) <= tolerance:
        return _coplanar_triangle_overlap(a, b, unit_a, tolerance)
    return True


def penetration_depth(a: np.ndarray, b: np.ndarray, *, tolerance: float = 1e-8) -> tuple[float, np.ndarray]:
    edges_a = np.roll(a, -1, axis=0) - a
    edges_b = np.roll(b, -1, axis=0) - b
    normal_a = np.cross(edges_a[0], edges_a[1])
    normal_b = np.cross(edges_b[0], edges_b[1])
    norm_a = float(np.linalg.norm(normal_a))
    norm_b = float(np.linalg.norm(normal_b))
    if norm_a <= 1e-18 or norm_b <= 1e-18:
        return 0.0, (a.mean(axis=0) + b.mean(axis=0)) * 0.5
    unit_a = normal_a / norm_a
    unit_b = normal_b / norm_b

    candidate_points: list[np.ndarray] = []
    deepest = 0.0
    for vertex in a:
        distance = float(np.dot(vertex - b[0], unit_b))
        if abs(distance) > tolerance and _point_in_triangle_projected(
            vertex, b, unit_b, tolerance
        ):
            deepest = max(deepest, abs(distance))
            candidate_points.append(vertex.copy())
    for vertex in b:
        distance = float(np.dot(vertex - a[0], unit_a))
        if abs(distance) > tolerance and _point_in_triangle_projected(
            vertex, a, unit_a, tolerance
        ):
            deepest = max(deepest, abs(distance))
            candidate_points.append(vertex.copy())

    if candidate_points:
        point = np.mean(np.asarray(candidate_points, dtype=np.float64), axis=0)
        return deepest, point

    # The surfaces cross, but no triangle vertex projects inside the opposite
    # triangle. Report a conservative edge-crossing depth estimate.
    for origin_a, edge_a in zip(a, edges_a):
        for origin_b, edge_b in zip(b, edges_b):
            direction = np.cross(edge_a, edge_b)
            denominator = float(np.dot(direction, unit_b))
            if abs(denominator) <= 1e-14:
                continue
            parameter = float(np.dot(origin_b - origin_a, unit_b)) / denominator
            if -1e-8 <= parameter <= 1.0 + 1e-8:
                endpoint_distances = [
                    abs(float(np.dot(origin_a + parameter * edge_a - b[0], unit_b))),
                ]
                if endpoint_distances[0] > tolerance:
                    return endpoint_distances[0], origin_a + parameter * edge_a
    overlap_min = np.maximum(a.min(axis=0), b.min(axis=0))
    overlap_max = np.minimum(a.max(axis=0), b.max(axis=0))
    return 0.0, (overlap_min + overlap_max) * 0.5


class UniformGridDetector:
    """Rebuild a uniform grid for each deformed frame, then test nearby pairs."""

    def __init__(
        self,
        rest_vertices: np.ndarray,
        triangles: np.ndarray,
        triangle_regions: list[str],
        *,
        cell_size: float | None = None,
        tolerance: float = 1e-7,
    ) -> None:
        self.rest_vertices = np.asarray(rest_vertices, dtype=np.float64)
        self.triangles = np.asarray(triangles, dtype=np.int64)
        self.triangle_regions = list(triangle_regions)
        self.triangle_vertex_sets = {
            triangle_id: set(int(value) for value in triangle)
            for triangle_id, triangle in enumerate(self.triangles)
        }
        if len(self.triangle_regions) != len(self.triangles):
            raise ValueError("triangle_regions length must match triangles")
        if self.triangles.size:
            rest_triangles = self.rest_vertices[self.triangles]
            extents = rest_triangles.max(axis=1) - rest_triangles.min(axis=1)
            max_extents = np.max(extents, axis=1)
            median_extent = float(np.median(max_extents[max_extents > 0.0]))
            chosen = 2.6 * median_extent
        else:
            chosen = 0.1
        self.cell_size = max(float(cell_size if cell_size is not None else chosen), 1e-5)
        self.tolerance = float(tolerance)

    @property
    def triangle_count(self) -> int:
        return len(self.triangles)

    def detect(
        self,
        frame: int,
        vertices: np.ndarray,
        previous_pairs: Iterable[tuple[int, int]] | None = None,
    ) -> list[Intersection]:
        vertices = np.asarray(vertices, dtype=np.float64)
        if vertices.shape != self.rest_vertices.shape:
            raise ValueError("deformed vertices do not match rest mesh shape")
        if len(self.triangles) == 0:
            return []
        previous = set(previous_pairs or ())
        deformed_triangles = vertices[self.triangles]
        tri_min = deformed_triangles.min(axis=1)
        tri_max = deformed_triangles.max(axis=1)

        grid: dict[tuple[int, int, int], list[int]] = {}
        mins = np.floor(tri_min / self.cell_size).astype(np.int64)
        maxs = np.floor(tri_max / self.cell_size).astype(np.int64)
        for triangle_id in range(len(self.triangles)):
            for gx in range(int(mins[triangle_id, 0]), int(maxs[triangle_id, 0]) + 1):
                for gy in range(int(mins[triangle_id, 1]), int(maxs[triangle_id, 1]) + 1):
                    for gz in range(int(mins[triangle_id, 2]), int(maxs[triangle_id, 2]) + 1):
                        grid.setdefault((gx, gy, gz), []).append(triangle_id)

        candidate_pairs: set[tuple[int, int]] = set()
        for triangle_ids in grid.values():
            if len(triangle_ids) < 2:
                continue
            ordered = sorted(triangle_ids)
            for left_index in range(len(ordered) - 1):
                tri_a = ordered[left_index]
                set_a = self.triangle_vertex_sets[tri_a]
                for right_index in range(left_index + 1, len(ordered)):
                    tri_b = ordered[right_index]
                    if not set_a.isdisjoint(self.triangle_vertex_sets[tri_b]):
                        continue
                    aabb_overlap = (
                        tri_max[tri_a, 0] >= tri_min[tri_b, 0] - self.tolerance
                        and tri_max[tri_b, 0] >= tri_min[tri_a, 0] - self.tolerance
                        and tri_max[tri_a, 1] >= tri_min[tri_b, 1] - self.tolerance
                        and tri_max[tri_b, 1] >= tri_min[tri_a, 1] - self.tolerance
                        and tri_max[tri_a, 2] >= tri_min[tri_b, 2] - self.tolerance
                        and tri_max[tri_b, 2] >= tri_min[tri_a, 2] - self.tolerance
                    )
                    if aabb_overlap:
                        candidate_pairs.add((tri_a, tri_b))

        intersections: list[Intersection] = []
        for tri_a, tri_b in sorted(candidate_pairs):
            if not triangles_intersect(
                deformed_triangles[tri_a],
                deformed_triangles[tri_b],
                tolerance=self.tolerance,
            ):
                continue
            depth, point = penetration_depth(
                deformed_triangles[tri_a],
                deformed_triangles[tri_b],
                tolerance=self.tolerance,
            )
            intersections.append(
                Intersection(
                    frame=frame,
                    tri_a=tri_a,
                    tri_b=tri_b,
                    regions=(self.triangle_regions[tri_a], self.triangle_regions[tri_b]),
                    depth=float(depth),
                    status="carried" if (tri_a, tri_b) in previous else "new",
                    point=tuple(float(value) for value in point),
                )
            )
        return intersections

    def detect_sequence(self, frames: np.ndarray) -> list[list[Intersection]]:
        result: list[list[Intersection]] = []
        previous: set[tuple[int, int]] = set()
        for frame_id, vertices in enumerate(frames):
            found = self.detect(frame_id, vertices, previous)
            result.append(found)
            previous = {item.pair for item in found}
        return result
