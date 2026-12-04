"""Least-squares conformal mapping and deterministic UV atlas packing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable
import math

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.linalg import lsqr

from .errors import ConstraintError, topology_error
from .mesh import Edge, Mesh, UnwrapConstraints, edge_length
from .topology import Component, require_disk_components


@dataclass
class ComponentUV:
    id: int
    face_indices: tuple[int, ...]
    vertices: tuple[int, ...]
    wedges: tuple[int, ...]
    uv: np.ndarray
    anchor_vertices: tuple[int, int]
    atlas_offset: tuple[float, float]
    component_scale_before_atlas: float
    area_3d: float
    uv_area: float
    positive_face_count: int
    negative_face_count: int
    zero_face_count: int
    boundary_loops: tuple[tuple[int, ...], ...]

    @property
    def mixed_orientation(self) -> bool:
        return self.positive_face_count > 0 and self.negative_face_count > 0


@dataclass
class UnwrapResult:
    mesh_fingerprint: str
    cut_edges: frozenset[Edge]
    components: tuple[ComponentUV, ...]
    face_uv: np.ndarray
    face_uv_vertex_ids: np.ndarray
    uv_vertices: tuple[dict, ...]
    atlas_scale: float
    constraints: UnwrapConstraints

    def vertex_uv_for_component(self, component_id: int) -> dict[int, np.ndarray]:
        for component in self.components:
            if component.id == component_id:
                result: dict[int, np.ndarray] = {}
                for wedge, vertex in enumerate(component.wedges):
                    result.setdefault(int(vertex), component.uv[wedge].copy())
                return result
        raise KeyError(component_id)

    def wedge_uv_for_component(self, component_id: int) -> list[dict]:
        for component in self.components:
            if component.id == component_id:
                return [
                    {
                        "wedge": int(wedge),
                        "vertex": int(global_vertex),
                        "uv": component.uv[wedge].tolist(),
                    }
                    for wedge, global_vertex in enumerate(component.wedges)
                ]
        raise KeyError(component_id)

    def component_summary(self) -> list[dict]:
        return [
            {
                "id": component.id,
                "faces": list(component.face_indices),
                "vertices": list(component.vertices),
                "wedges": list(component.wedges),
                "wedge_count": len(component.wedges),
                "anchor_vertices": list(component.anchor_vertices),
                "area_3d": float(component.area_3d),
                "uv_area": float(component.uv_area),
                "component_scale_before_atlas": float(
                    component.component_scale_before_atlas
                ),
                "atlas_offset": list(component.atlas_offset),
                "positive_faces": component.positive_face_count,
                "negative_faces": component.negative_face_count,
                "zero_area_uv_faces": component.zero_face_count,
                "mixed_orientation": component.mixed_orientation,
                "boundary_loops": [list(loop) for loop in component.boundary_loops],
            }
            for component in self.components
        ]

    def to_dict(self) -> dict:
        return {
            "mesh_fingerprint": self.mesh_fingerprint,
            "cut_edges": [list(e) for e in sorted(self.cut_edges)],
            "atlas_scale": float(self.atlas_scale),
            "components": self.component_summary(),
            "uv_vertices": list(self.uv_vertices),
            "face_uv_vertex_ids": self.face_uv_vertex_ids.tolist(),
            "face_uv": self.face_uv.tolist(),
            "constraints": self.constraints.to_dict(),
        }


def _triangle_3d_area(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    return 0.5 * float(np.linalg.norm(np.cross(b - a, c - a)))


def _first_boundary_wedge(component: Component, global_vertex: int) -> int | None:
    for wedge in component.boundary_wedges:
        if component.wedges[wedge] == global_vertex:
            return int(wedge)
    return None


def _component_anchor_wedges(
    mesh: Mesh,
    component: Component,
    constraints: UnwrapConstraints,
) -> tuple[int, int]:
    overrides = constraints.per_component.get(component.id, {})
    explicit = constraints.fixed_vertices_per_component.get(component.id)
    if explicit is None and "fixed_vertices" in overrides:
        value = overrides["fixed_vertices"]
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ConstraintError(
                "E_CONSTRAINT",
                "per-component fixed_vertices must be a pair",
                {"component": component.id, "value": value},
            )
        explicit = (int(value[0]), int(value[1]))
    if explicit is not None:
        a, b = explicit
        if a == b or a not in component.vertices or b not in component.vertices:
            raise ConstraintError(
                "E_CONSTRAINT",
                "fixed vertices must be distinct vertices of the component",
                {
                    "component": component.id,
                    "fixed_vertices": [a, b],
                    "component_vertices": list(component.vertices[:20]),
                },
            )
        if a not in component.boundary_vertices or b not in component.boundary_vertices:
            raise ConstraintError(
                "E_CONSTRAINT",
                "fixed vertices must lie on the component boundary",
                {
                    "component": component.id,
                    "fixed_vertices": [a, b],
                },
            )
        wedge_a = _first_boundary_wedge(component, int(a))
        wedge_b = _first_boundary_wedge(component, int(b))
        if wedge_a is None or wedge_b is None or wedge_a == wedge_b:
            raise ConstraintError(
                "E_CONSTRAINT",
                "fixed vertices could not be resolved to distinct boundary wedges",
                {
                    "component": component.id,
                    "fixed_vertices": [a, b],
                },
            )
        return int(wedge_a), int(wedge_b)

    boundaries = [int(w) for w in component.boundary_wedges]
    if len(boundaries) < 2:
        raise topology_error(
            "component boundary has fewer than two distinct vertices",
            {
                "failed_components": [
                    {
                        "component": component.id,
                        "boundary_vertices": list(component.boundary_vertices),
                    }
                ]
            },
        )
    strategy = str(overrides.get("boundary_strategy", constraints.boundary_strategy))
    if strategy == "first_two":
        return boundaries[0], boundaries[1]
    if strategy == "longest_edge":
        candidates = [
            (
                -edge_length(mesh.vertices, edge),
                _first_boundary_wedge(component, edge[0]),
                _first_boundary_wedge(component, edge[1]),
            )
            for edge in sorted(component.boundary_edges)
        ]
        usable = [entry for entry in candidates if entry[1] is not None and entry[2] is not None]
        if not usable:
            raise topology_error(
                "component has no boundary edge for fixed-edge strategy",
                {"failed_components": [{"component": component.id}]},
            )
        _, a, b = min(usable)
        if int(a) == int(b):
            return boundaries[0], boundaries[1]
        return int(a), int(b)
    if strategy == "two_farthest":
        wedge_global_vertices = np.asarray(
            [component.wedges[wedge] for wedge in boundaries], dtype=np.int64
        )
        points = mesh.vertices[wedge_global_vertices]
        best = (-1.0, -1, -1)
        for i in range(len(boundaries)):
            delta = points[i + 1 :] - points[i]
            if len(delta) == 0:
                continue
            distances = np.einsum("ij,ij->i", delta, delta)
            j_offset = int(np.argmax(distances))
            distance = float(distances[j_offset])
            j = i + 1 + j_offset
            candidate = (distance, -boundaries[i], -boundaries[j])
            if candidate > best:
                best = candidate
        if best[0] <= 0:
            raise topology_error(
                "could not choose two non-coincident boundary anchors",
                {"failed_components": [{"component": component.id}]},
            )
        return int(-best[1]), int(-best[2])
    raise ConstraintError(
        "E_CONSTRAINT",
        "unknown boundary_strategy",
        {
            "component": component.id,
            "boundary_strategy": strategy,
            "supported": ["two_farthest", "first_two", "longest_edge"],
        },
    )


def _lscm_local_coordinates(
    vertices: np.ndarray,
    local_faces: np.ndarray,
) -> tuple[np.ndarray, csr_matrix]:
    """Assemble the real 2x2 LSCM least-squares system for one component."""

    face_count = len(local_faces)
    vertex_count = len(vertices)
    row_count = face_count * 2
    rows: list[int] = []
    cols: list[int] = []
    values: list[float] = []

    for face_index, (i0, i1, i2) in enumerate(local_faces):
        p0, p1, p2 = vertices[i0], vertices[i1], vertices[i2]
        e1 = p1 - p0
        e2 = p2 - p0
        length = float(np.linalg.norm(e1))
        if length <= 1e-14:
            raise topology_error(
                "triangle collapsed while constructing LSCM local coordinates",
                {"face": int(face_index)},
            )
        x2 = float(np.dot(e2, e1) / length)
        y2 = math.sqrt(max(0.0, float(np.dot(e2, e2)) - x2 * x2))
        if y2 <= 1e-14:
            raise topology_error(
                "triangle is numerically degenerate",
                {"face": int(face_index)},
            )
        local = np.asarray([[0.0, 0.0], [length, 0.0], [x2, y2]])
        matrix = np.asarray(
            [[local[1, 0] - local[0, 0], local[2, 0] - local[0, 0]],
             [local[1, 1] - local[0, 1], local[2, 1] - local[0, 1]]]
        )
        targets = np.asarray([[1.0, 0.0], [0.0, 1.0]])
        gradients = np.linalg.solve(matrix.T, targets).T
        gradient0 = -gradients[0] - gradients[1]
        face_gradients = (gradient0, gradients[0], gradients[1])
        weight = math.sqrt(max(0.5 * length * y2, 1e-16))
        row_a = face_index * 2
        row_b = row_a + 1
        for corner, (gx, gy) in enumerate(face_gradients):
            vertex = int(local_faces[face_index, corner])
            u_col, v_col = vertex * 2, vertex * 2 + 1
            rows.extend([row_a, row_a, row_b, row_b])
            cols.extend([u_col, v_col, u_col, v_col])
            values.extend([gx * weight, -gy * weight, gy * weight, gx * weight])
    matrix = coo_matrix(
        (values, (rows, cols)), shape=(row_count, vertex_count * 2)
    ).tocsr()
    return local, matrix


def _solve_lscm(
    mesh: Mesh,
    component: Component,
    constraints: UnwrapConstraints,
) -> tuple[np.ndarray, tuple[int, int]]:
    global_vertices = np.asarray(component.wedges, dtype=np.int64)
    local_vertices = mesh.vertices[global_vertices]
    local_faces = np.asarray(component.corner_wedges, dtype=np.int64)
    local_a, local_b = _component_anchor_wedges(mesh, component, constraints)
    anchor_a, anchor_b = (
        int(component.wedges[local_a]),
        int(component.wedges[local_b]),
    )
    anchor_distance = float(
        np.linalg.norm(mesh.vertices[anchor_a] - mesh.vertices[anchor_b])
    )
    if anchor_distance <= 1e-14:
        raise topology_error(
            "fixed boundary anchors coincide geometrically",
            {"failed_components": [{"component": component.id}]},
        )

    _, matrix = _lscm_local_coordinates(local_vertices, local_faces)
    variable_count = matrix.shape[1]
    fixed_variables = np.asarray(
        [2 * local_a, 2 * local_a + 1, 2 * local_b, 2 * local_b + 1],
        dtype=np.int64,
    )
    fixed_values = np.asarray([0.0, 0.0, anchor_distance, 0.0], dtype=np.float64)
    free_mask = np.ones(variable_count, dtype=bool)
    free_mask[fixed_variables] = False
    free_variables = np.flatnonzero(free_mask)
    if free_variables.size == 0:
        solution = np.zeros(variable_count, dtype=np.float64)
    else:
        free_matrix = matrix[:, free_variables]
        right_hand_side = -matrix[:, fixed_variables] @ fixed_values
        solution_free = lsqr(
            free_matrix,
            right_hand_side,
            atol=1e-12,
            btol=1e-12,
            conlim=1e10,
            iter_lim=max(1000, 8 * free_variables.size),
        )[0]
        solution = np.zeros(variable_count, dtype=np.float64)
        solution[free_variables] = solution_free
    solution[fixed_variables] = fixed_values
    if not np.all(np.isfinite(solution)):
        raise topology_error(
            "LSCM solve produced non-finite coordinates",
            {"failed_components": [{"component": component.id}]},
        )
    uv = solution.reshape((-1, 2))

    # Mirror a globally reflected result so the majority of faces are positive.
    signed = _signed_uv_areas(uv, local_faces)
    if float(np.sum(signed)) < 0:
        uv[:, 1] *= -1.0
        uv = _translate_to_bbox_origin(uv)
    return uv, (anchor_a, anchor_b)


def _signed_uv_areas(uv: np.ndarray, local_faces: np.ndarray) -> np.ndarray:
    p0 = uv[local_faces[:, 0]]
    p1 = uv[local_faces[:, 1]]
    p2 = uv[local_faces[:, 2]]
    return 0.5 * (
        (p1[:, 0] - p0[:, 0]) * (p2[:, 1] - p0[:, 1])
        - (p1[:, 1] - p0[:, 1]) * (p2[:, 0] - p0[:, 0])
    )


def _translate_to_bbox_origin(uv: np.ndarray) -> np.ndarray:
    minimum = np.min(uv, axis=0)
    return uv - minimum


def _bbox(uv: np.ndarray) -> tuple[float, float, float, float]:
    minimum = np.min(uv, axis=0)
    maximum = np.max(uv, axis=0)
    return float(minimum[0]), float(minimum[1]), float(maximum[0]), float(maximum[1])


def _orientation_counts(
    uv: np.ndarray,
    local_faces: np.ndarray,
    face_areas_3d: np.ndarray,
) -> tuple[int, int, int]:
    signed = _signed_uv_areas(uv, local_faces)
    tolerance = np.maximum(face_areas_3d, 1e-15) * 1e-10
    positive = int(np.count_nonzero(signed > tolerance))
    negative = int(np.count_nonzero(signed < -tolerance))
    zero = int(len(signed) - positive - negative)
    return positive, negative, zero


def _pack_components(
    normalized_uv: dict[int, np.ndarray],
) -> tuple[dict[int, np.ndarray], dict[int, tuple[float, float]], float]:
    if not normalized_uv:
        return {}, {}, 1.0
    boxes = {cid: _bbox(uv) for cid, uv in normalized_uv.items()}
    widths = {cid: max(b[2] - b[0], 1e-9) for cid, b in boxes.items()}
    heights = {cid: max(b[3] - b[1], 1e-9) for cid, b in boxes.items()}
    total_box_area = sum(widths[cid] * heights[cid] for cid in normalized_uv)
    bin_width = max(
        max(widths.values()),
        math.sqrt(total_box_area) * 1.35,
    )
    gap = bin_width * 0.025
    order = sorted(
        normalized_uv,
        key=lambda cid: (-heights[cid], -widths[cid], cid),
    )
    placements_before_scale: dict[int, tuple[float, float]] = {}
    packed: dict[int, np.ndarray] = {}
    cursor_x = gap
    cursor_y = gap
    row_height = 0.0
    maximum_x = 0.0
    maximum_y = 0.0
    for cid in order:
        width, height = widths[cid], heights[cid]
        if cursor_x + width + gap > bin_width and row_height > 0:
            cursor_x = gap
            cursor_y += row_height + gap
            row_height = 0.0
        local = normalized_uv[cid].copy()
        b = boxes[cid]
        local[:, 0] -= b[0]
        local[:, 1] -= b[1]
        local[:, 0] += cursor_x
        local[:, 1] += cursor_y
        packed[cid] = local
        placements_before_scale[cid] = (float(cursor_x), float(cursor_y))
        cursor_x += width + gap
        row_height = max(row_height, height)
        maximum_x = max(maximum_x, cursor_x)
        maximum_y = max(maximum_y, cursor_y + row_height)

    padding = 0.02
    canvas = max(maximum_x, maximum_y, 1e-9)
    scale = (1.0 - 2.0 * padding) / canvas
    for cid in packed:
        packed[cid] = packed[cid] * scale + padding
    placements = {
        cid: (
            float(x * scale + padding),
            float(y * scale + padding),
        )
        for cid, (x, y) in placements_before_scale.items()
    }
    return packed, placements, float(scale)


def unwrap_mesh(
    mesh: Mesh,
    cut_edges: Iterable[Edge] | None = None,
    constraints: UnwrapConstraints | None = None,
    *,
    require_disk: bool = True,
) -> UnwrapResult:
    cuts = frozenset(mesh.seams if cut_edges is None else cut_edges)
    constraints = constraints or mesh.constraints
    components = (
        require_disk_components(mesh, cuts)
        if require_disk
        else require_disk_components(mesh, cuts)
    )
    raw_component_data: list[dict] = []
    normalized: dict[int, np.ndarray] = {}
    for component in components:
        local_vertices = np.asarray(component.wedges, dtype=np.int64)
        local_faces = np.asarray(component.corner_wedges, dtype=np.int64)
        uv, anchors = _solve_lscm(mesh, component, constraints)
        p0 = mesh.vertices[local_vertices[local_faces[:, 0]]]
        p1 = mesh.vertices[local_vertices[local_faces[:, 1]]]
        p2 = mesh.vertices[local_vertices[local_faces[:, 2]]]
        face_areas = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
        signed = _signed_uv_areas(uv, local_faces)
        uv_area = float(np.sum(np.abs(signed)))
        if uv_area <= 1e-15:
            raise topology_error(
                "LSCM mapping collapsed a component to zero UV area",
                {"failed_components": [{"component": component.id}]},
            )
        area_3d = float(np.sum(face_areas))
        component_scale = math.sqrt(area_3d / uv_area)
        centroid = np.mean(uv, axis=0)
        uv = (uv - centroid) * component_scale + centroid
        normalized[component.id] = _translate_to_bbox_origin(uv)
        positive, negative, zero = _orientation_counts(uv, local_faces, face_areas)
        raw_component_data.append(
            {
                "component": component,
                "local_global_vertices": local_vertices,
                "local_faces": local_faces,
                "uv": normalized[component.id],
                "anchors": anchors,
                "component_scale": component_scale,
                "area_3d": area_3d,
                "uv_area_before_atlas": uv_area * component_scale * component_scale,
                "positive": positive,
                "negative": negative,
                "zero": zero,
            }
        )

    packed, placements, atlas_scale = _pack_components(normalized)
    face_uv = np.full((mesh.n_faces, 3, 2), np.nan, dtype=np.float64)
    face_uv_vertex_ids = np.full((mesh.n_faces, 3), -1, dtype=np.int64)
    uv_vertices: list[dict] = []
    component_results: list[ComponentUV] = []
    next_uv_vertex_id = 0
    for data in raw_component_data:
        component: Component = data["component"]
        uv = packed[component.id]
        local_faces = data["local_faces"]
        local_vertices = data["local_global_vertices"]
        split_ids: list[int] = []
        for local_id, global_vertex in enumerate(local_vertices):
            split_ids.append(next_uv_vertex_id)
            uv_vertices.append(
                {
                    "id": next_uv_vertex_id,
                    "component": component.id,
                    "vertex": int(global_vertex),
                    "wedge": int(local_id),
                    "uv": [float(uv[local_id, 0]), float(uv[local_id, 1])],
                }
            )
            next_uv_vertex_id += 1
        for local_face_index, global_face_index in enumerate(component.face_indices):
            oriented_face = component.oriented_faces[local_face_index]
            original_face = mesh.faces[global_face_index]
            for original_corner, global_vertex in enumerate(original_face):
                oriented_corner = int(
                    np.flatnonzero(oriented_face == int(global_vertex))[0]
                )
                local_vertex = int(local_faces[local_face_index, oriented_corner])
                face_uv[global_face_index, original_corner] = uv[local_vertex]
                face_uv_vertex_ids[global_face_index, original_corner] = split_ids[
                    local_vertex
                ]
        signed_after = _signed_uv_areas(uv, local_faces)
        uv_area_after = float(np.sum(np.abs(signed_after)))
        component_results.append(
            ComponentUV(
                id=component.id,
                face_indices=component.face_indices,
                vertices=component.vertices,
                wedges=tuple(int(v) for v in component.wedges),
                uv=uv,
                anchor_vertices=data["anchors"],
                atlas_offset=placements.get(component.id, (0.0, 0.0)),
                component_scale_before_atlas=float(data["component_scale"]),
                area_3d=float(data["area_3d"]),
                uv_area=uv_area_after,
                positive_face_count=data["positive"],
                negative_face_count=data["negative"],
                zero_face_count=data["zero"],
                boundary_loops=component.boundary_loops,
            )
        )
    return UnwrapResult(
        mesh_fingerprint=mesh.fingerprint(),
        cut_edges=cuts,
        components=tuple(component_results),
        face_uv=face_uv,
        face_uv_vertex_ids=face_uv_vertex_ids,
        uv_vertices=tuple(uv_vertices),
        atlas_scale=atlas_scale,
        constraints=constraints,
    )
