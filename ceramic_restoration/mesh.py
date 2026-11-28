from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

from .io import load_mesh_descriptor, write_mesh_binary
from .util import angle_between_deg, unit_vector


@dataclass
class Mesh:
    vertices: np.ndarray
    faces: np.ndarray
    face_regions: np.ndarray | None = None
    name: str = "mesh"

    def __post_init__(self) -> None:
        self.vertices = np.asarray(self.vertices, dtype=np.float64)
        self.faces = np.asarray(self.faces, dtype=np.int64)
        if self.vertices.ndim != 2 or self.vertices.shape[1] != 3:
            raise ValueError("vertices must have shape (N, 3)")
        if self.faces.ndim != 2 or self.faces.shape[1] != 3:
            raise ValueError("faces must have shape (M, 3)")
        if self.faces.size and (self.faces.min() < 0 or self.faces.max() >= len(self.vertices)):
            raise ValueError("face index outside vertex range")
        if self.face_regions is None:
            self.face_regions = np.full(len(self.faces), "original", dtype=object)
        else:
            self.face_regions = np.asarray(self.face_regions, dtype=object)
            if len(self.face_regions) != len(self.faces):
                raise ValueError("face_regions length must match faces")

    @property
    def vertex_count(self) -> int:
        return int(self.vertices.shape[0])

    @property
    def face_count(self) -> int:
        return int(self.faces.shape[0])

    def copy(self) -> "Mesh":
        return Mesh(
            self.vertices.copy(),
            self.faces.copy(),
            self.face_regions.copy() if self.face_regions is not None else None,
            self.name,
        )

    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        return self.vertices.min(axis=0), self.vertices.max(axis=0)

    def save(self, directory: str | Path, stem: str, extra: dict | None = None) -> dict:
        return write_mesh_binary(directory, stem, self.vertices, self.faces, extra=extra)

    @classmethod
    def load(cls, descriptor_path: str | Path, name: str | None = None) -> "Mesh":
        vertices, faces, descriptor = load_mesh_descriptor(descriptor_path)
        return cls(vertices, faces, name=name or descriptor.get("stem", "mesh"))


def triangle_areas(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    a = vertices[faces[:, 0]]
    b = vertices[faces[:, 1]]
    c = vertices[faces[:, 2]]
    return 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)


def face_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    a = vertices[faces[:, 0]]
    b = vertices[faces[:, 1]]
    c = vertices[faces[:, 2]]
    normals = np.cross(b - a, c - a)
    lengths = np.linalg.norm(normals, axis=1)
    valid = lengths > 1.0e-15
    normals[valid] /= lengths[valid, None]
    normals[~valid] = 0.0
    return normals


def vertex_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    a = vertices[faces[:, 0]]
    b = vertices[faces[:, 1]]
    c = vertices[faces[:, 2]]
    cross = np.cross(b - a, c - a)
    normals = np.zeros_like(vertices, dtype=np.float64)
    for corner in range(3):
        np.add.at(normals, faces[:, corner], cross)
    lengths = np.linalg.norm(normals, axis=1)
    valid = lengths > 1.0e-15
    normals[valid] /= lengths[valid, None]
    normals[~valid] = np.array([0.0, 0.0, 1.0])
    return normals


def mesh_edges(faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    edges = np.concatenate(
        [
            faces[:, [0, 1]],
            faces[:, [1, 2]],
            faces[:, [2, 0]],
        ],
        axis=0,
    )
    face_ids = np.tile(np.arange(len(faces), dtype=np.int64), 3)
    return edges, face_ids


def undirected_edge_key(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def build_edge_incidence(faces: np.ndarray) -> dict[tuple[int, int], list[tuple[int, int, int]]]:
    incidence: dict[tuple[int, int], list[tuple[int, int, int]]] = {}
    for face_id, face in enumerate(faces):
        for a, b in ((int(face[0]), int(face[1])), (int(face[1]), int(face[2])), (int(face[2]), int(face[0]))):
            incidence.setdefault(undirected_edge_key(a, b), []).append((a, b, face_id))
    return incidence


def boundary_directed_edges(faces: np.ndarray) -> list[tuple[int, int, int]]:
    incidence = build_edge_incidence(faces)
    directed: list[tuple[int, int, int]] = []
    for values in incidence.values():
        if len(values) == 1:
            directed.append(values[0])
    directed.sort(key=lambda item: (item[0], item[1], item[2]))
    return directed


def boundary_edges_with_face(faces: np.ndarray) -> list[tuple[int, int, int]]:
    return boundary_directed_edges(faces)


def boundary_edge_incidence(faces: np.ndarray) -> list[tuple[int, int, int]]:
    """Return undirected boundary edges with their single incident face."""

    incidence = build_edge_incidence(faces)
    result: list[tuple[int, int, int]] = []
    for (a, b), values in incidence.items():
        if len(values) == 1:
            result.append((a, b, values[0][2]))
    result.sort()
    return result


def _ordered_component_loops(directed: list[tuple[int, int, int]]) -> list[list[tuple[int, int, int]]]:
    outgoing: dict[int, list[tuple[int, int, int]]] = {}
    for item in directed:
        outgoing.setdefault(item[0], []).append(item)
    for values in outgoing.values():
        values.sort()

    used: set[tuple[int, int, int]] = set()
    loops: list[list[tuple[int, int, int]]] = []
    all_items = sorted(directed)
    for start in all_items:
        if start in used:
            continue
        loop: list[tuple[int, int, int]] = []
        current = start
        guard = 0
        while current not in used:
            used.add(current)
            loop.append(current)
            candidates = [item for item in outgoing.get(current[1], []) if item not in used]
            if not candidates:
                break
            # Prefer the candidate belonging to the same incident face in an
            # ordinary manifold loop.  This keeps accidental non-manifold
            # vertices deterministic without hiding them.
            same_face = [item for item in candidates if item[2] == current[2]]
            current = same_face[0] if same_face else candidates[0]
            guard += 1
            if guard > len(directed) + 5:
                break
        if loop:
            loops.append(loop)
    loops.sort(key=lambda item: min(edge[0] for edge in item))
    return loops


def orient_boundary_loop(loop_vertices: list[int], vertices: np.ndarray) -> list[int]:
    if len(loop_vertices) < 3:
        return loop_vertices
    points = vertices[np.asarray(loop_vertices)]
    center = points.mean(axis=0)
    normal = np.cross(points[1] - points[0], points[2] - points[0])
    normal = unit_vector(normal, np.array([0.0, 0.0, 1.0]))
    signed = 0.0
    for index in range(len(points)):
        p = points[index] - center
        q = points[(index + 1) % len(points)] - center
        signed += 0.5 * float(np.dot(np.cross(p, q), normal))
    if signed < 0:
        return list(reversed(loop_vertices))
    return loop_vertices


def extract_boundary_loops(faces: np.ndarray, vertices: np.ndarray) -> list[list[int]]:
    directed = boundary_directed_edges(faces)
    loops: list[list[int]] = []
    for loop_edges in _ordered_component_loops(directed):
        loop_vertices = [int(loop_edges[0][0])]
        for edge in loop_edges:
            next_vertex = int(edge[1])
            if next_vertex != loop_vertices[-1]:
                loop_vertices.append(next_vertex)
        if len(loop_vertices) >= 2 and loop_vertices[-1] == loop_vertices[0]:
            loop_vertices.pop()
        # Remove unexpected repeats while preserving order.
        seen: set[int] = set()
        unique: list[int] = []
        for vertex in loop_vertices:
            if vertex not in seen:
                unique.append(vertex)
                seen.add(vertex)
        if len(unique) >= 3:
            loops.append(orient_boundary_loop(unique, vertices))
    return loops


def polygon_area_and_normal(points: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    points = np.asarray(points, dtype=np.float64)
    if len(points) < 3:
        return 0.0, points.mean(axis=0) if len(points) else np.zeros(3), np.array([0.0, 0.0, 1.0])
    center = points.mean(axis=0)
    vector_area = np.zeros(3, dtype=np.float64)
    for index in range(len(points)):
        vector_area += np.cross(points[index] - center, points[(index + 1) % len(points)] - center)
    area = 0.5 * float(np.linalg.norm(vector_area))
    normal = unit_vector(vector_area, np.array([0.0, 0.0, 1.0]))
    return area, center, normal


def boundary_vertex_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    normals = vertex_normals(vertices, faces)
    return normals


def build_topology(mesh: Mesh) -> dict:
    incidence = build_edge_incidence(mesh.faces)
    edge_counts = np.fromiter((len(values) for values in incidence.values()), dtype=np.int64)
    directed = boundary_directed_edges(mesh.faces)
    loops = extract_boundary_loops(mesh.faces, mesh.vertices)
    return {
        "vertex_count": mesh.vertex_count,
        "face_count": mesh.face_count,
        "edge_count": int(len(incidence)),
        "boundary_edge_count": int(len(directed)),
        "boundary_loop_count": int(len(loops)),
        "boundary_loops": loops,
        "nonmanifold_edge_count": int(np.sum(edge_counts > 2)),
    }


def merge_meshes(meshes: Iterable[Mesh]) -> Mesh:
    vertices_parts: list[np.ndarray] = []
    faces_parts: list[np.ndarray] = []
    region_parts: list[np.ndarray] = []
    offset = 0
    for mesh in meshes:
        vertices_parts.append(mesh.vertices)
        faces_parts.append(mesh.faces + offset)
        region_parts.append(mesh.face_regions)
        offset += mesh.vertex_count
    return Mesh(
        np.concatenate(vertices_parts, axis=0),
        np.concatenate(faces_parts, axis=0),
        np.concatenate(region_parts, axis=0),
    )


def remap_faces(faces: np.ndarray, mapping: dict[int, int]) -> np.ndarray:
    result = np.asarray(faces, dtype=np.int64).copy()
    for old, new in mapping.items():
        result[result == old] = new
    return result


def triangle_centroids(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    return vertices[faces].mean(axis=1)


def triangle_adjacency(faces: np.ndarray) -> list[set[int]]:
    incidence = build_edge_incidence(faces)
    adjacency: list[set[int]] = [set() for _ in range(len(faces))]
    for values in incidence.values():
        if len(values) == 2:
            first, second = values[0][2], values[1][2]
            adjacency[first].add(second)
            adjacency[second].add(first)
    return adjacency


def face_vertex_normals(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    normals = vertex_normals(vertices, faces)
    return normals[faces]


def boundary_angle_for_face_pair(
    original_normal: np.ndarray,
    patch_normal: np.ndarray,
) -> float:
    return float(angle_between_deg(original_normal, patch_normal))
