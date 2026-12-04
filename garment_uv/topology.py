"""Cut-aware mesh components, boundary loops and disk-topology checks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

from .errors import topology_error
from .mesh import Edge, Mesh, canonical_edge, edge_length


def build_edge_faces(faces: np.ndarray) -> dict[Edge, list[int]]:
    result: dict[Edge, list[int]] = {}
    for face_index, (a, b, c) in enumerate(faces):
        for u, v in ((a, b), (b, c), (c, a)):
            key = canonical_edge(int(u), int(v))
            result.setdefault(key, []).append(face_index)
    return result


def face_adjacency(
    faces: np.ndarray,
    edge_faces: dict[Edge, list[int]],
    cut_edges: Iterable[Edge] = (),
) -> list[list[int]]:
    cuts = frozenset(cut_edges)
    adjacency: list[list[int]] = [[] for _ in range(len(faces))]
    for edge, incident in edge_faces.items():
        if edge in cuts or len(incident) != 2:
            continue
        a, b = incident
        adjacency[a].append(b)
        adjacency[b].append(a)
    for neighbours in adjacency:
        neighbours.sort()
    return adjacency


def _directed_edge_in_face(face: Sequence[int], edge: Edge) -> tuple[int, int] | None:
    for i in range(3):
        u, v = int(face[i]), int(face[(i + 1) % 3])
        if canonical_edge(u, v) == edge:
            return u, v
    return None


def _orient_component_faces(
    faces: np.ndarray,
    face_indices: Sequence[int],
    edge_faces: dict[Edge, list[int]],
    cut_edges: frozenset[Edge],
) -> tuple[np.ndarray, bool]:
    """Orient faces consistently across all non-cut shared edges."""

    local_faces = [int(f) for f in face_indices]
    local_index = {f: i for i, f in enumerate(local_faces)}
    oriented = np.asarray(faces[local_faces], dtype=np.int64).copy()
    flip: list[bool | None] = [None] * len(local_faces)
    neighbours: list[dict[Edge, int]] = [{} for _ in local_faces]
    for edge, incident in edge_faces.items():
        if edge in cut_edges or len(incident) != 2:
            continue
        if incident[0] not in local_index or incident[1] not in local_index:
            continue
        a = local_index[incident[0]]
        b = local_index[incident[1]]
        neighbours[a][edge] = b
        neighbours[b][edge] = a

    # Component must be face-connected across non-cut edges.  Start each
    # unvisited face in case malformed input produced several pieces.
    for start in range(len(local_faces)):
        if flip[start] is not None:
            continue
        flip[start] = False
        queue = [start]
        while queue:
            current = queue.pop()
            current_face = oriented[current]
            for edge, other in neighbours[current].items():
                current_direction = _directed_edge_in_face(current_face, edge)
                other_original_direction = _directed_edge_in_face(
                    faces[local_faces[other]], edge
                )
                if current_direction is None or other_original_direction is None:
                    continue
                required_flip = current_direction == other_original_direction
                if flip[other] is None:
                    flip[other] = required_flip
                    queue.append(other)
                else:
                    other_face = oriented[other]
                    if flip[other]:
                        other_face = other_face[::-1].copy()
                    actual_direction = _directed_edge_in_face(other_face, edge)
                    if actual_direction == current_direction:
                        return oriented, False

    for i, should_flip in enumerate(flip):
        if should_flip:
            oriented[i] = oriented[i][::-1]
    return oriented, True


class _DisjointSet:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))
        self.rank = [0] * size

    def find(self, x: int) -> int:
        parent = self.parent
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1


def _boundary_loops_and_stats(
    faces: np.ndarray,
    component_face_indices: Sequence[int],
    oriented_faces: np.ndarray,
    edge_faces: dict[Edge, list[int]],
    cut_edges: frozenset[Edge],
) -> tuple[
    list[tuple[int, ...]],
    int,
    int,
    bool,
    np.ndarray,
    tuple[int, ...],
    tuple[int, ...],
]:
    """Trace boundary loops and compute the cut-surface Euler characteristic."""

    face_count = len(oriented_faces)
    corner_count = face_count * 3
    dsu = _DisjointSet(corner_count)
    local_face_index = {
        int(global_face): local_face
        for local_face, global_face in enumerate(component_face_indices)
    }

    corner_lookup: dict[tuple[int, int], int] = {}
    for local_face, face in enumerate(oriented_faces):
        for local_vertex, global_vertex in enumerate(face):
            corner_lookup[(local_face, int(global_vertex))] = local_face * 3 + local_vertex

    internal_edges: set[Edge] = set()
    boundary_halfedges = 0

    # Union corner copies across every non-cut shared edge.  This correctly
    # splits a vertex when two or more cut edges meet there.
    for edge, incident in edge_faces.items():
        if edge in cut_edges or len(incident) != 2:
            continue
        if incident[0] not in local_face_index or incident[1] not in local_face_index:
            continue
        f0 = local_face_index[incident[0]]
        f1 = local_face_index[incident[1]]
        for endpoint in edge:
            c0 = corner_lookup.get((f0, endpoint))
            c1 = corner_lookup.get((f1, endpoint))
            if c0 is not None and c1 is not None:
                dsu.union(c0, c1)

    # Count edge sides belonging to this component.  A cut edge contributes
    # one boundary half-edge per incident component face.
    for local_face, face in enumerate(oriented_faces):
        for i in range(3):
            u, v = int(face[i]), int(face[(i + 1) % 3])
            edge = canonical_edge(u, v)
            incident = edge_faces[edge]
            if edge in cut_edges or len(incident) == 1:
                boundary_halfedges += 1
            elif len(incident) == 2:
                internal_edges.add(edge)

    # Build half-edge twins for non-cut shared edges.
    halfedge_count = face_count * 3
    directed_to_halfedge: dict[tuple[int, int], int] = {}
    for local_face, face in enumerate(oriented_faces):
        for i in range(3):
            hid = local_face * 3 + i
            directed_to_halfedge[(int(face[i]), int(face[(i + 1) % 3]))] = hid

    twin = [-1] * halfedge_count
    for (u, v), hid in directed_to_halfedge.items():
        edge = canonical_edge(u, v)
        if edge in cut_edges:
            continue
        twin[hid] = directed_to_halfedge.get((v, u), -1)

    def next_in_face(hid: int) -> int:
        base = (hid // 3) * 3
        return base + ((hid % 3) + 1) % 3

    def tail(hid: int) -> int:
        local_face = hid // 3
        return int(oriented_faces[local_face, hid % 3])

    def next_boundary(hid: int) -> int:
        current = next_in_face(hid)
        seen: set[int] = set()
        while twin[current] != -1:
            if current in seen:
                return -1
            seen.add(current)
            current = next_in_face(twin[current])
        return current

    boundaries = [hid for hid in range(halfedge_count) if twin[hid] == -1]
    visited: set[int] = set()
    loops: list[tuple[int, ...]] = []
    dangling = False
    for start in boundaries:
        if start in visited:
            continue
        current = start
        vertices: list[int] = []
        local_seen: set[int] = set()
        while current != -1 and current not in local_seen:
            local_seen.add(current)
            vertices.append(tail(current))
            nxt = next_boundary(current)
            if nxt == start:
                current = start
                break
            if nxt in visited:
                dangling = True
                break
            current = nxt
        if current == start and not dangling:
            visited.update(local_seen)
            if len(vertices) >= 3:
                loops.append(tuple(vertices))
        else:
            visited.update(local_seen)
            if len(vertices) >= 3:
                loops.append(tuple(vertices))

    # Count vertex equivalence classes over this component's corners.  Each
    # class is a wedge on the cut surface; seam sides deliberately receive
    # different wedge ids.
    roots = [dsu.find(i) for i in range(corner_count)]
    root_minimum: dict[int, int] = {}
    for corner, root in enumerate(roots):
        root_minimum[root] = min(root_minimum.get(root, corner), corner)
    ordered_roots = sorted(root_minimum, key=lambda root: root_minimum[root])
    compact = {root: index for index, root in enumerate(ordered_roots)}
    corner_wedges = np.asarray(
        [compact[root] for root in roots], dtype=np.int64
    ).reshape((face_count, 3))
    wedge_vertices: list[int] = []
    for root in ordered_roots:
        corner = root_minimum[root]
        local_face, local_corner = divmod(corner, 3)
        wedge_vertices.append(int(oriented_faces[local_face, local_corner]))
    boundary_wedges = tuple(
        sorted({int(corner_wedges[hid // 3, hid % 3]) for hid in boundaries})
    )
    vertex_classes = len(ordered_roots)
    chi = vertex_classes - (len(internal_edges) + boundary_halfedges) + face_count
    good_boundary = len(loops) == 1 and not dangling
    return (
        loops,
        int(chi),
        int(len(loops)),
        good_boundary,
        corner_wedges,
        tuple(wedge_vertices),
        boundary_wedges,
    )


@dataclass
class Component:
    id: int
    face_indices: tuple[int, ...]
    oriented_faces: np.ndarray
    vertices: tuple[int, ...]
    wedges: tuple[int, ...]
    corner_wedges: np.ndarray
    boundary_vertices: tuple[int, ...]
    boundary_wedges: tuple[int, ...]
    boundary_edges: frozenset[Edge]
    cut_edges: frozenset[Edge]
    boundary_loops: tuple[tuple[int, ...], ...]
    cut_boundary_loops: tuple[tuple[int, ...], ...]
    euler_characteristic: int
    boundary_count: int
    orientable: bool
    is_disk: bool

    @property
    def boundary_loop_length(self) -> float:
        raise NotImplementedError("lengths require mesh vertices")

    def to_dict(self, vertices: np.ndarray) -> dict:
        def loop_payload(loop: tuple[int, ...]) -> dict:
            edges = [
                canonical_edge(loop[i], loop[(i + 1) % len(loop)])
                for i in range(len(loop))
            ]
            length = sum(edge_length(vertices, e) for e in edges)
            return {
                "vertices": list(loop),
                "edges": [list(e) for e in edges],
                "length": float(length),
                "contains_cut": any(e in self.cut_edges for e in edges),
            }

        return {
            "id": int(self.id),
            "faces": list(self.face_indices),
            "vertices": list(self.vertices),
            "wedges": list(self.wedges),
            "face_count": len(self.face_indices),
            "boundary_vertices": list(self.boundary_vertices),
            "boundary_wedges": list(self.boundary_wedges),
            "boundary_edges": [list(e) for e in sorted(self.boundary_edges)],
            "cut_edges": [list(e) for e in sorted(self.cut_edges)],
            "boundary_loops": [loop_payload(loop) for loop in self.boundary_loops],
            "cut_boundary_loops": [
                loop_payload(loop) for loop in self.cut_boundary_loops
            ],
            "euler_characteristic": int(self.euler_characteristic),
            "boundary_count": int(self.boundary_count),
            "orientable": bool(self.orientable),
            "is_disk": bool(self.is_disk),
        }


def split_components(mesh: Mesh, cut_edges: Iterable[Edge] | None = None) -> list[Component]:
    cuts = frozenset(mesh.seams if cut_edges is None else cut_edges)
    edge_faces = build_edge_faces(mesh.faces)
    adjacency = face_adjacency(mesh.faces, edge_faces, cuts)
    visited: set[int] = set()
    face_groups: list[list[int]] = []
    for start in range(mesh.n_faces):
        if start in visited:
            continue
        stack = [start]
        visited.add(start)
        group: list[int] = []
        while stack:
            current = stack.pop()
            group.append(current)
            for neighbour in reversed(adjacency[current]):
                if neighbour not in visited:
                    visited.add(neighbour)
                    stack.append(neighbour)
        group.sort()
        face_groups.append(group)

    components: list[Component] = []
    for component_id, group in enumerate(face_groups):
        oriented, orientable = _orient_component_faces(
            mesh.faces, group, edge_faces, cuts
        )
        (
            loops,
            chi,
            boundary_count,
            good_boundary,
            corner_wedges,
            wedge_vertices,
            boundary_wedges,
        ) = _boundary_loops_and_stats(
            mesh.faces, group, oriented, edge_faces, cuts
        )
        loops = tuple(_canonical_boundary_loop(loop) for loop in loops)
        boundary_vertices_set: set[int] = set()
        boundary_edge_set: set[Edge] = set()
        for loop in loops:
            boundary_vertices_set.update(loop)
            for i in range(len(loop)):
                boundary_edge_set.add(canonical_edge(loop[i], loop[(i + 1) % len(loop)]))
        cut_loop_list = [
            loop
            for loop in loops
            if any(
                canonical_edge(loop[i], loop[(i + 1) % len(loop)]) in cuts
                for i in range(len(loop))
            )
        ]
        vertices = tuple(sorted({int(v) for face in oriented for v in face}))
        component_cut_edges = frozenset(
            canonical_edge(int(face[i]), int(face[(i + 1) % 3]))
            for face in oriented
            for i in range(3)
            if canonical_edge(int(face[i]), int(face[(i + 1) % 3])) in cuts
        )
        components.append(
            Component(
                id=component_id,
                face_indices=tuple(group),
                oriented_faces=oriented,
                vertices=vertices,
                wedges=wedge_vertices,
                corner_wedges=corner_wedges,
                boundary_vertices=tuple(sorted(boundary_vertices_set)),
                boundary_wedges=boundary_wedges,
                boundary_edges=frozenset(boundary_edge_set),
                cut_edges=component_cut_edges,
                boundary_loops=loops,
                cut_boundary_loops=tuple(cut_loop_list),
                euler_characteristic=chi,
                boundary_count=boundary_count,
                orientable=orientable,
                is_disk=bool(orientable and chi == 1 and boundary_count == 1 and good_boundary),
            )
        )
    return components


def _canonical_boundary_loop(loop: tuple[int, ...]) -> tuple[int, ...]:
    if not loop:
        return loop
    rotations = [loop[i:] + loop[:i] for i in range(len(loop))]
    return min(rotations)


def analyze_mesh(mesh: Mesh, cut_edges: Iterable[Edge] | None = None) -> dict:
    components = split_components(mesh, cut_edges)
    cuts = frozenset(mesh.seams if cut_edges is None else cut_edges)
    result = {
        "mesh_fingerprint": mesh.fingerprint(),
        "seams": [list(e) for e in sorted(cuts)],
        "component_count": len(components),
        "components": [c.to_dict(mesh.vertices) for c in components],
    }
    failed = [c for c in components if not c.is_disk]
    result["non_disk_components"] = [c.id for c in failed]
    result["all_disk"] = len(failed) == 0
    return result


def require_disk_components(mesh: Mesh, cut_edges: Iterable[Edge]) -> list[Component]:
    components = split_components(mesh, cut_edges)
    failed = [c for c in components if not c.is_disk]
    if failed:
        payload = []
        for component in failed:
            payload.append(
                {
                    "component": int(component.id),
                    "faces": list(component.face_indices),
                    "euler_characteristic": int(component.euler_characteristic),
                    "boundary_count": int(component.boundary_count),
                    "orientable": bool(component.orientable),
                }
            )
        raise topology_error(
            "one or more cut components are not topological disks",
            {
                "failed_components": payload,
                "criterion": "Euler characteristic 1, exactly one boundary loop, orientable",
            },
        )
    return components
