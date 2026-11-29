"""Camera rays, triangle intersections, and primary G-buffer generation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .scene import Camera, Scene

RAY_EPSILON = 1.0e-5
SURFACE_OFFSET = 2.0e-4


def normalize(vector: np.ndarray, axis: int = -1) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float64)
    length = np.linalg.norm(array, axis=axis, keepdims=True)
    return array / np.maximum(length, 1e-15)


def tangent_frame(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = normalize(normal)
    helper = np.array([1.0, 0.0, 0.0])
    if abs(float(np.dot(n, helper))) > 0.9:
        helper = np.array([0.0, 1.0, 0.0])
    tangent = normalize(np.cross(helper, n))
    bitangent = np.cross(n, tangent)
    return tangent, bitangent


def camera_basis(camera: Camera) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    forward = normalize(camera.target - camera.position)
    right = np.cross(forward, camera.up)
    if np.linalg.norm(right) < 1e-12:
        right = np.cross(forward, np.array([0.0, 0.0, 1.0]))
    right = normalize(right)
    up = normalize(np.cross(right, forward))
    return right, up, forward


def camera_rays(camera: Camera, height: int, width: int) -> np.ndarray:
    right, up, forward = camera_basis(camera)
    aspect = width / float(height)
    tan_half = np.tan(np.deg2rad(camera.fov_degrees) * 0.5)
    x = (2.0 * (np.arange(width) + 0.5) / width - 1.0) * aspect * tan_half
    y = (1.0 - 2.0 * (np.arange(height) + 0.5) / height) * tan_half
    xx, yy = np.meshgrid(x, y)
    directions = (
        forward[None, None, :]
        + right[None, None, :] * xx[:, :, None]
        + up[None, None, :] * yy[:, :, None]
    )
    return normalize(directions.reshape(-1, 3)).reshape(height, width, 3)


@dataclass
class HitResult:
    t: np.ndarray
    triangle: np.ndarray
    u: np.ndarray
    v: np.ndarray
    hit: np.ndarray


@dataclass
class GBuffer:
    height: int
    width: int
    hit: np.ndarray
    position: np.ndarray
    normal: np.ndarray
    depth: np.ndarray
    mesh_index: np.ndarray
    triangle_index: np.ndarray
    material_index: np.ndarray
    ray_direction: np.ndarray
    camera_position: np.ndarray


class Geometry:
    """Flattened scene triangles with a vectorized Moller-Trumbore query."""

    def __init__(self, scene: Scene):
        self.scene = scene
        (
            self.triangles,
            self.triangle_mesh_index,
            self.triangle_material_index,
            self.triangle_normals,
        ) = scene.triangle_data()
        self.v0 = self.triangles[:, 0]
        self.e1 = self.triangles[:, 1] - self.triangles[:, 0]
        self.e2 = self.triangles[:, 2] - self.triangles[:, 0]

        vertex_offsets = []
        offset = 0
        for mesh in scene.meshes:
            vertex_offsets.append(offset)
            offset += len(mesh.vertices)
        self.vertex_offsets = vertex_offsets
        self.tri_vertex_global = np.concatenate(
            [mesh.indices + vertex_offsets[i] for i, mesh in enumerate(scene.meshes)],
            axis=0,
        )
        self.vertex_normals = np.concatenate([mesh.normals for mesh in scene.meshes], axis=0)
        self.mesh_closed = np.zeros(len(scene.meshes), dtype=bool)
        for mesh_index, mesh in enumerate(scene.meshes):
            coordinates = [
                tuple(round(float(value), 7) for value in vertex)
                for vertex in mesh.vertices
            ]
            edges: dict[
                tuple[tuple[float, float, float], tuple[float, float, float]],
                int,
            ] = {}
            for triangle in mesh.indices:
                for first, second in (
                    (int(triangle[0]), int(triangle[1])),
                    (int(triangle[1]), int(triangle[2])),
                    (int(triangle[2]), int(triangle[0])),
                ):
                    a, b = coordinates[first], coordinates[second]
                    edge = (a, b) if a <= b else (b, a)
                    edges[edge] = edges.get(edge, 0) + 1
            self.mesh_closed[mesh_index] = bool(edges) and all(
                count == 2 for count in edges.values()
            )

        material_ids = list(scene.materials)
        self.material_ids = material_ids
        self.diffuse = np.stack([scene.materials[key].diffuse for key in material_ids])
        self.metallic = np.array([scene.materials[key].metallic for key in material_ids])
        self.roughness = np.array([scene.materials[key].roughness for key in material_ids])
        self.ior = np.array([scene.materials[key].ior for key in material_ids])

        bounds_min, bounds_max = scene.bounds()
        self.scene_diagonal = float(np.linalg.norm(bounds_max - bounds_min))
        self.max_ray_distance = max(self.scene_diagonal * 1.5, 1.0)

    @property
    def triangle_count(self) -> int:
        return len(self.triangles)

    def intersect_batch(
        self,
        origins: np.ndarray,
        directions: np.ndarray,
        max_t: np.ndarray | float | None = None,
        t_min: float = RAY_EPSILON,
    ) -> HitResult:
        origins = np.asarray(origins, dtype=np.float64)
        directions = np.asarray(directions, dtype=np.float64)
        if origins.shape != directions.shape or origins.ndim != 2 or origins.shape[1] != 3:
            raise ValueError("origins and directions must have matching [N, 3] shape")
        count = len(origins)
        best_t = np.full(count, np.inf, dtype=np.float64)
        best_triangle = np.full(count, -1, dtype=np.int32)
        best_u = np.zeros(count, dtype=np.float64)
        best_v = np.zeros(count, dtype=np.float64)
        if max_t is None:
            limit = np.full(count, np.inf, dtype=np.float64)
        else:
            limit = np.broadcast_to(np.asarray(max_t, dtype=np.float64), (count,))

        for triangle_index in range(self.triangle_count):
            pvec = np.cross(directions, self.e2[triangle_index])
            det = np.einsum("ij,j->i", pvec, self.e1[triangle_index])
            valid = np.abs(det) > 1e-12
            if not np.any(valid):
                continue
            inv_det = np.zeros(count, dtype=np.float64)
            inv_det[valid] = 1.0 / det[valid]
            tvec = origins - self.v0[triangle_index]
            u = np.einsum("ij,ij->i", tvec, pvec) * inv_det
            qvec = np.cross(tvec, self.e1[triangle_index])
            v = np.einsum("ij,ij->i", directions, qvec) * inv_det
            t = np.einsum("ij,j->i", qvec, self.e2[triangle_index]) * inv_det
            valid &= (u >= -1e-9) & (u <= 1.0 + 1e-9)
            valid &= (v >= -1e-9) & (u + v <= 1.0 + 1e-9)
            valid &= (t > t_min) & (t < limit)
            improve = valid & (t < best_t - 1e-12)
            if np.any(improve):
                best_t[improve] = t[improve]
                best_triangle[improve] = triangle_index
                best_u[improve] = u[improve]
                best_v[improve] = v[improve]
        return HitResult(
            t=best_t,
            triangle=best_triangle,
            u=best_u,
            v=best_v,
            hit=best_triangle >= 0,
        )

    def normals_at(
        self,
        triangle_indices: np.ndarray,
        u: np.ndarray,
        v: np.ndarray,
        incoming_directions: np.ndarray | None = None,
    ) -> np.ndarray:
        triangle_indices = np.asarray(triangle_indices, dtype=np.int64)
        valid = triangle_indices >= 0
        normals = np.zeros((len(triangle_indices), 3), dtype=np.float64)
        if np.any(valid):
            corners = self.tri_vertex_global[triangle_indices[valid]]
            n0 = self.vertex_normals[corners[:, 0]]
            n1 = self.vertex_normals[corners[:, 1]]
            n2 = self.vertex_normals[corners[:, 2]]
            uu = u[valid, None]
            vv = v[valid, None]
            normals[valid] = (1.0 - uu - vv) * n0 + uu * n1 + vv * n2
        lengths = np.linalg.norm(normals, axis=1)
        bad = lengths < 1e-12
        if np.any(bad):
            normals[bad] = self.triangle_normals[triangle_indices[bad]]
            lengths = np.linalg.norm(normals, axis=1)
        normals /= np.maximum(lengths[:, None], 1e-15)
        if incoming_directions is not None:
            incoming = np.asarray(incoming_directions, dtype=np.float64)
            flip = np.einsum("ij,ij->i", normals, incoming) > 0.0
            normals[flip] *= -1.0
        return normals

    def positions_at(
        self,
        origins: np.ndarray,
        directions: np.ndarray,
        t: np.ndarray,
    ) -> np.ndarray:
        return np.asarray(origins) + np.asarray(t)[:, None] * np.asarray(directions)


def build_gbuffer(scene: Scene, camera: Camera, geometry: Geometry) -> GBuffer:
    height, width = scene.resolution
    directions = camera_rays(camera, height, width)
    flat_directions = directions.reshape(-1, 3)
    origins = np.broadcast_to(camera.position, flat_directions.shape)
    result = geometry.intersect_batch(origins, flat_directions)

    hit = result.hit.reshape(height, width)
    depth = np.where(hit, result.t.reshape(height, width), np.inf)
    position = np.zeros((height, width, 3), dtype=np.float64)
    normal = np.zeros((height, width, 3), dtype=np.float64)
    mesh_index = np.full((height, width), -1, dtype=np.int32)
    triangle_index = np.full((height, width), -1, dtype=np.int32)
    material_index = np.full((height, width), -1, dtype=np.int32)
    hit_flat = result.hit
    if np.any(hit_flat):
        hit_indices = np.nonzero(hit_flat)[0]
        hit_positions = geometry.positions_at(
            origins[hit_indices], flat_directions[hit_indices], result.t[hit_indices]
        )
        hit_normals = geometry.normals_at(
            result.triangle[hit_indices],
            result.u[hit_indices],
            result.v[hit_indices],
            flat_directions[hit_indices],
        )
        position.reshape(-1, 3)[hit_indices] = hit_positions
        normal.reshape(-1, 3)[hit_indices] = hit_normals
        tri = result.triangle[hit_indices]
        triangle_index.reshape(-1)[hit_indices] = tri
        mesh_index.reshape(-1)[hit_indices] = geometry.triangle_mesh_index[tri]
        material_index.reshape(-1)[hit_indices] = geometry.triangle_material_index[tri]

    return GBuffer(
        height=height,
        width=width,
        hit=hit,
        position=position,
        normal=normal,
        depth=depth,
        mesh_index=mesh_index,
        triangle_index=triangle_index,
        material_index=material_index,
        ray_direction=directions,
        camera_position=camera.position.copy(),
    )


def points_inside_geometry(
    geometry: Geometry,
    points: np.ndarray,
    direction: np.ndarray | None = None,
) -> np.ndarray:
    """Ray-parity containment test used to reject probes embedded in solids."""

    points = np.asarray(points, dtype=np.float64)
    if len(points) == 0:
        return np.zeros(0, dtype=bool)
    if direction is None:
        direction = normalize(np.array([0.17320508, 0.31415927, 0.9330127]))
    directions = np.broadcast_to(direction, points.shape)
    inside = np.zeros(len(points), dtype=bool)
    for mesh_index in np.nonzero(geometry.mesh_closed)[0]:
        triangle_indices = np.nonzero(geometry.triangle_mesh_index == mesh_index)[0]
        parity = np.zeros(len(points), dtype=np.int64)
        for triangle_index in triangle_indices:
            pvec = np.cross(directions, geometry.e2[triangle_index])
            det = np.einsum("ij,j->i", pvec, geometry.e1[triangle_index])
            valid = np.abs(det) > 1e-12
            inv_det = np.zeros(len(points), dtype=np.float64)
            inv_det[valid] = 1.0 / det[valid]
            tvec = points - geometry.v0[triangle_index]
            u = np.einsum("ij,ij->i", tvec, pvec) * inv_det
            qvec = np.cross(tvec, geometry.e1[triangle_index])
            v = np.einsum("ij,ij->i", directions, qvec) * inv_det
            t = np.einsum("ij,j->i", qvec, geometry.e2[triangle_index]) * inv_det
            crossing = (
                valid
                & (u >= 0.0)
                & (v >= 0.0)
                & (u + v <= 1.0)
                & (t > RAY_EPSILON)
            )
            parity += crossing.astype(np.int64)
        inside |= (parity % 2) == 1
    return inside
