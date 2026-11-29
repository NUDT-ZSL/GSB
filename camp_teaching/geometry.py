from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class Hit:
    t: float
    point: tuple[float, float, float]
    category: str
    object_id: str
    object_kind: str
    triangle_index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "object_id": self.object_id,
            "object_kind": self.object_kind,
            "t": self.t,
            "point": list(self.point),
            "triangle_index": self.triangle_index,
        }


def segment_aabb_intersection(
    origin: np.ndarray,
    direction: np.ndarray,
    t_max: float,
    minimum: np.ndarray,
    maximum: np.ndarray,
    epsilon: float = 1e-12,
) -> bool:
    t_near = 0.0
    t_far = t_max
    for axis in range(3):
        if abs(direction[axis]) <= epsilon:
            if origin[axis] < minimum[axis] or origin[axis] > maximum[axis]:
                return False
            continue
        inverse = 1.0 / direction[axis]
        first = (minimum[axis] - origin[axis]) * inverse
        second = (maximum[axis] - origin[axis]) * inverse
        if first > second:
            first, second = second, first
        t_near = max(t_near, first)
        t_far = min(t_far, second)
        if t_near > t_far:
            return False
    return t_far >= 0.0 and t_near <= t_max


class TriangleMesh:
    def __init__(self, vertices: np.ndarray, triangles: np.ndarray):
        self.vertices = np.asarray(vertices, dtype=np.float64)
        self.triangles = np.asarray(triangles, dtype=np.int64)
        self.triangle_vertices = self.vertices[self.triangles]
        self.v0 = self.triangle_vertices[:, 0, :]
        self.edge1 = self.triangle_vertices[:, 1, :] - self.v0
        self.edge2 = self.triangle_vertices[:, 2, :] - self.v0
        self.minimum = np.min(self.vertices, axis=0)
        self.maximum = np.max(self.vertices, axis=0)

    def intersects_segment(
        self,
        origin: np.ndarray,
        direction: np.ndarray,
        t_max: float,
        epsilon: float = 1e-12,
    ) -> bool:
        if not segment_aabb_intersection(
            origin, direction, t_max, self.minimum, self.maximum
        ):
            return False
        result = self.intersect(origin, direction, t_min=0.0, t_max=t_max, epsilon=epsilon)
        return result is not None

    def intersect(
        self,
        origin: np.ndarray,
        direction: np.ndarray,
        t_min: float,
        t_max: float,
        epsilon: float = 1e-9,
    ) -> tuple[float, int] | None:
        if not segment_aabb_intersection(
            origin, direction, t_max, self.minimum, self.maximum
        ):
            return None
        pvec = np.cross(np.broadcast_to(direction, self.edge2.shape), self.edge2)
        determinant = np.einsum("ij,ij->i", self.edge1, pvec)
        valid = np.abs(determinant) > epsilon
        if not np.any(valid):
            return None
        inverse = np.zeros_like(determinant)
        inverse[valid] = 1.0 / determinant[valid]
        tvec = origin - self.v0
        u = np.einsum("ij,ij->i", tvec, pvec) * inverse
        qvec = np.cross(tvec, self.edge1)
        v = np.einsum("ij,ij->i", np.broadcast_to(direction, qvec.shape), qvec) * inverse
        t = np.einsum("ij,ij->i", self.edge2, qvec) * inverse
        valid &= u >= -epsilon
        valid &= v >= -epsilon
        valid &= u + v <= 1.0 + epsilon
        valid &= t > t_min
        valid &= t < t_max
        if not np.any(valid):
            return None
        candidate_indices = np.flatnonzero(valid)
        best_offset = candidate_indices[np.argmin(t[candidate_indices])]
        return float(t[best_offset]), int(best_offset)


class HeightField:
    def __init__(self, terrain: dict[str, Any]):
        origin = np.asarray(terrain["origin"], dtype=np.float64)
        cell_size = np.asarray(terrain["cell_size"], dtype=np.float64)
        heights = np.asarray(terrain["heights"], dtype=np.float64)
        self.origin = origin
        self.cell_size = cell_size
        self.heights = heights
        self.rows, self.columns = heights.shape
        self.diagonal = terrain.get("diagonal", "p00_p11")
        vertices = []
        for row in range(self.rows):
            for column in range(self.columns):
                vertices.append(
                    [
                        origin[0] + column * cell_size[0],
                        origin[1] + heights[row, column],
                        origin[2] + row * cell_size[1],
                    ]
                )
        self.vertices = np.asarray(vertices, dtype=np.float64)
        triangles = []
        for row in range(self.rows - 1):
            for column in range(self.columns - 1):
                p00 = row * self.columns + column
                p10 = p00 + 1
                p01 = p00 + self.columns
                p11 = p01 + 1
                if self.diagonal == "p00_p11":
                    triangles.append([p00, p10, p11])
                    triangles.append([p00, p11, p01])
                else:
                    triangles.append([p00, p10, p01])
                    triangles.append([p10, p11, p01])
        self.triangles = np.asarray(triangles, dtype=np.int64)
        self.mesh = TriangleMesh(self.vertices, self.triangles)

    def contains_planar(self, x: float, z: float) -> bool:
        max_x = self.origin[0] + (self.columns - 1) * self.cell_size[0]
        max_z = self.origin[2] + (self.rows - 1) * self.cell_size[1]
        return (
            self.origin[0] - 1e-12 <= x <= max_x + 1e-12
            and self.origin[2] - 1e-12 <= z <= max_z + 1e-12
        )

    def height_at(self, x: float, z: float) -> float | None:
        if not self.contains_planar(x, z):
            return None
        column_float = (x - self.origin[0]) / self.cell_size[0]
        row_float = (z - self.origin[2]) / self.cell_size[1]
        column = min(int(np.floor(column_float)), self.columns - 2)
        row = min(int(np.floor(row_float)), self.rows - 2)
        fx = column_float - column
        fz = row_float - row
        h00 = self.heights[row, column]
        h10 = self.heights[row, column + 1]
        h01 = self.heights[row + 1, column]
        h11 = self.heights[row + 1, column + 1]
        if self.diagonal == "p00_p11":
            if fx >= fz:
                height = h00 + fx * (h10 - h00) + fz * (h11 - h10)
            else:
                height = h00 + fz * (h01 - h00) + fx * (h11 - h01)
        elif fx + fz <= 1.0:
            height = h00 + fx * (h10 - h00) + fz * (h01 - h00)
        else:
            height = (
                h11
                + (1.0 - fx) * (h01 - h11)
                + (1.0 - fz) * (h10 - h11)
            )
        return float(self.origin[1] + height)


def ray_from_points(origin: np.ndarray, target: np.ndarray) -> tuple[np.ndarray, float]:
    delta = target - origin
    distance = float(np.linalg.norm(delta))
    if distance <= 1e-15:
        raise ValueError("ray origin and target must differ")
    return delta / distance, distance
