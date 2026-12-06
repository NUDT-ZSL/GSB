"""Triangle mesh topology derived from vertices/faces.

The canonical edge enumeration (sorted undirected vertex pairs) is shared by the
generator (so seeded edge ids are stable) and the defect detector.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class MeshTopology:
    vertex_count: int
    face_count: int
    faces: np.ndarray            # (F, 3) int64
    edges: np.ndarray            # (E, 2) int64, sorted by (a, b)
    edge_rest_length: np.ndarray  # (E,) float64
    edge_to_faces: list[list[int]]
    vertex_faces: list[list[int]]
    face_neighbors: list[list[int]]
    incident_face_mask: np.ndarray  # (V, F) bool
    edge_index_map: dict[tuple[int, int], int]

    def edge_id(self, vertex_a: int, vertex_b: int) -> int:
        pair = (min(int(vertex_a), int(vertex_b)), max(int(vertex_a), int(vertex_b)))
        return self.edge_index_map[pair]

    def vertex_adjacency(self) -> list[set[int]]:
        adjacency: list[set[int]] = [set() for _ in range(self.vertex_count)]
        for a, b in self.edges:
            adjacency[int(a)].add(int(b))
            adjacency[int(b)].add(int(a))
        return adjacency

    def local_face_mask(self, radius: int = 2) -> np.ndarray:
        """``(V, F)`` mask of faces topologically close to each vertex.

        A face is local to vertex ``v`` when any of its vertices is within graph
        distance ``radius`` of ``v`` (the vertex itself included via incidence).
        Penetration tests skip these pairs so ordinary smooth-tube neighbours
        and end caps are not reported as self-penetration.
        """
        adjacency = self.vertex_adjacency()
        mask = np.zeros((self.vertex_count, self.face_count), dtype=bool)
        for vertex in range(self.vertex_count):
            frontier = {vertex}
            visited = {vertex}
            for _ in range(radius):
                next_frontier: set[int] = set()
                for node in frontier:
                    next_frontier |= adjacency[node]
                next_frontier -= visited
                visited |= next_frontier
                frontier = next_frontier
            for face_id, face in enumerate(self.faces):
                if any(int(node) in visited for node in face):
                    mask[vertex, face_id] = True
        return mask


def build_topology(vertices: np.ndarray, faces: np.ndarray) -> MeshTopology:
    vertices = np.asarray(vertices, dtype=np.float64)
    faces = np.asarray(faces, dtype=np.int64)
    vertex_count = vertices.shape[0]
    face_count = faces.shape[0]

    edge_set: set[tuple[int, int]] = set()
    edge_to_faces_raw: dict[tuple[int, int], list[int]] = {}
    vertex_faces: list[list[int]] = [[] for _ in range(vertex_count)]
    for face_id, (a, b, c) in enumerate(faces):
        for vertex in (a, b, c):
            if not (0 <= int(vertex) < vertex_count):
                from .errors import MeshStructureError

                raise MeshStructureError(
                    f"Face {face_id} references vertex id {int(vertex)} outside [0, {vertex_count - 1}].",
                    details={"face_id": face_id, "vertex_id": int(vertex)},
                )
            vertex_faces[int(vertex)].append(face_id)
        for edge in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a))):
            pair = (min(edge), max(edge))
            edge_set.add(pair)
            edge_to_faces_raw.setdefault(pair, []).append(face_id)

    edges = np.array(sorted(edge_set), dtype=np.int64)
    edge_index_map = {tuple(pair): edge_id for edge_id, pair in enumerate(edges)}
    edge_rest_length = np.linalg.norm(vertices[edges[:, 0]] - vertices[edges[:, 1]], axis=1)
    edge_to_faces = [edge_to_faces_raw[tuple(pair)] for pair in edges]

    face_edges: list[list[int]] = []
    face_neighbors: list[set[int]] = [set() for _ in range(face_count)]
    for face_id, (a, b, c) in enumerate(faces):
        ids = [edge_index_map[(min(pair), max(pair))] for pair in ((a, b), (b, c), (c, a))]
        face_edges.append(ids)
    for edge_id, face_ids in enumerate(edge_to_faces):
        for face_id in face_ids:
            for other in face_ids:
                if other != face_id:
                    face_neighbors[face_id].add(other)

    incident = np.zeros((vertex_count, face_count), dtype=bool)
    for vertex_id, face_ids in enumerate(vertex_faces):
        incident[vertex_id, face_ids] = True

    return MeshTopology(
        vertex_count=vertex_count,
        face_count=face_count,
        faces=faces,
        edges=edges,
        edge_rest_length=edge_rest_length,
        edge_to_faces=edge_to_faces,
        vertex_faces=vertex_faces,
        face_neighbors=[sorted(neighbors) for neighbors in face_neighbors],
        incident_face_mask=incident,
        edge_index_map=edge_index_map,
    )


def face_normals(positions: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Outward-ish geometric normals for the fixed face winding."""
    a = positions[faces[:, 0]]
    b = positions[faces[:, 1]]
    c = positions[faces[:, 2]]
    normals = np.cross(b - a, c - a)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    return normals / np.maximum(lengths, 1e-12)
