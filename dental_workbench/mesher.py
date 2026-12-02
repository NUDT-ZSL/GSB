from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from .bspline import chord_error_at
from .model import EDGE_NAMES, DentalModel, MeshParameters, SurfacePatch
from .sampling import (
    evaluate_point_metric,
    physical_span,
)


@dataclass
class BoundarySampleSet:
    edge: str
    params: np.ndarray
    xyz: np.ndarray
    seam_key: tuple[Any, ...] | None = None
    shared: bool = False

    @property
    def count(self) -> int:
        return int(len(self.params))


@dataclass
class PatchMesh:
    patch_id: str
    vertices: np.ndarray
    uvs: np.ndarray
    faces: np.ndarray
    face_levels: np.ndarray
    face_chord_errors: np.ndarray
    face_triggers: list[tuple[str, ...]]
    face_cell_indices: np.ndarray
    vertex_is_boundary: np.ndarray
    boundary_samples: dict[str, BoundarySampleSet]
    cells: list["QuadCell"]
    edge_count: int
    version: int

    @property
    def face_count(self) -> int:
        return int(len(self.faces))


@dataclass(frozen=True)
class QuadCell:
    level: int
    i: int
    j: int
    target_level: int
    triggers: tuple[str, ...]

    @property
    def width(self) -> float:
        return 1.0 / float(2**self.level)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        width = self.width
        return self.i * width, (self.i + 1) * width, self.j * width, (self.j + 1) * width


def _curve_chord_error(curve, segments: int) -> float:
    params = np.linspace(0.0, 1.0, segments + 1)
    points = curve.evaluate(params)
    probe_fractions = (0.25, 0.5, 0.75)
    maximum = 0.0
    for fraction in probe_fractions:
        mid_t = (np.arange(segments) + fraction) / segments
        actual = curve.evaluate(mid_t)
        linear = points[:-1] * (1.0 - fraction) + points[1:] * fraction
        maximum = max(maximum, float(np.max(np.linalg.norm(actual - linear, axis=1))))
    return maximum


def _required_boundary_segments(curve, tolerance: float) -> int:
    segments = 4
    while segments <= 2048:
        error = _curve_chord_error(curve, segments)
        if error <= tolerance:
            return segments
        segments *= 2
    return 2048


def _sampling_key(u: float, v: float) -> tuple[float, float]:
    return round(float(u), 12), round(float(v), 12)


def _mutual_edge(
    model: DentalModel, patch: SurfacePatch, edge: str
) -> tuple[SurfacePatch, str, bool] | None:
    neighbor_id = patch.neighbors.get(edge)
    if neighbor_id is None or neighbor_id not in model.patches:
        return None
    neighbor = model.patches[neighbor_id]
    curve = patch.boundaries[edge].control_points
    for candidate_edge in EDGE_NAMES:
        if patch.patch_id not in neighbor.neighbors.values():
            return None
        other_curve = neighbor.boundaries[candidate_edge].control_points
        if other_curve.shape == curve.shape:
            if np.allclose(curve, other_curve, atol=1.0e-12, rtol=0.0):
                return neighbor, candidate_edge, False
            if np.allclose(curve[::-1], other_curve, atol=1.0e-12, rtol=0.0):
                return neighbor, candidate_edge, True
    return None


def boundary_sample_sets(
    model: DentalModel, parameters: MeshParameters
) -> dict[str, dict[str, BoundarySampleSet]]:
    """Sample patch edges; mutual seams use the same complete point set."""
    result: dict[str, dict[str, BoundarySampleSet]] = {
        pid: {} for pid in model.patches
    }
    tolerance = parameters.max_chord_error * 0.5
    visited: set[tuple[Any, ...]] = set()
    crown_ids = sorted((p.patch_id for p in model.crown_patches), key=lambda x: x)
    dyadic = np.linspace(0.0, 1.0, 2**parameters.max_level + 1)
    for patch_id in crown_ids:
        if patch_id not in result:
            continue
        patch = model.patches[patch_id]
        for edge in EDGE_NAMES:
            if edge in result[patch_id]:
                continue
            mutual = _mutual_edge(model, patch, edge)
            if mutual is not None:
                neighbor, neighbor_edge, reversed_orientation = mutual
                seam_key = tuple(sorted(((patch_id, edge), (neighbor.patch_id, neighbor_edge))))
                if seam_key in visited:
                    continue
                visited.add(seam_key)
                n_self = _required_boundary_segments(patch.boundaries[edge], tolerance)
                n_other = _required_boundary_segments(
                    neighbor.boundaries[neighbor_edge], tolerance
                )
                n = max(n_self, n_other)
                params = np.unique(np.concatenate([np.linspace(0.0, 1.0, n + 1), dyadic]))
                xyz = patch.boundaries[edge].evaluate(params)
                self_set = BoundarySampleSet(
                    edge=edge,
                    params=params.copy(),
                    xyz=xyz.copy(),
                    seam_key=seam_key,
                    shared=True,
                )
                result[patch_id][edge] = self_set
                if reversed_orientation:
                    other_params = 1.0 - params
                    order = np.argsort(other_params)
                    other_params = other_params[order]
                    other_xyz = xyz[order]
                else:
                    other_params = params.copy()
                    other_xyz = xyz.copy()
                result[neighbor.patch_id][neighbor_edge] = BoundarySampleSet(
                    edge=neighbor_edge,
                    params=other_params,
                    xyz=other_xyz,
                    seam_key=seam_key,
                    shared=True,
                )
            else:
                n = _required_boundary_segments(patch.boundaries[edge], tolerance)
                params = np.linspace(0.0, 1.0, n + 1)
                result[patch_id][edge] = BoundarySampleSet(
                    edge=edge,
                    params=params,
                    xyz=patch.boundaries[edge].evaluate(params),
                    seam_key=None,
                    shared=False,
                )
    return result


def _cell_target(
    patch: SurfacePatch,
    bounds: tuple[float, float, float, float],
    parameters: MeshParameters,
    clearance: Callable[[SurfacePatch, np.ndarray], float],
    span: float,
) -> tuple[int, tuple[str, ...]]:
    u0, u1, v0, v1 = bounds
    increments = (0.0, 0.25, 0.5, 0.75, 1.0)
    us = tuple(u0 + fraction * (u1 - u0) for fraction in increments)
    vs = tuple(v0 + fraction * (v1 - v0) for fraction in increments)
    target = parameters.min_level
    curvature_trigger = False
    gap_trigger = False
    for u in us:
        for v in vs:
            metric = evaluate_point_metric(patch, u, v, parameters, clearance, span)
            target = max(target, metric.target_level)
            curvature_trigger = curvature_trigger or "curvature" in metric.triggers
            gap_trigger = gap_trigger or "gap" in metric.triggers
    for record in patch.contact_points:
        u = float(record.get("u", -1.0))
        v = float(record.get("v", -1.0))
        if u0 <= u <= u1 and v0 <= v <= v1:
            metric = evaluate_point_metric(patch, u, v, parameters, clearance, span)
            target = max(target, metric.target_level)
            curvature_trigger = curvature_trigger or "curvature" in metric.triggers
            gap_trigger = gap_trigger or "gap" in metric.triggers
    triggers = tuple(
        name
        for name, active in (("curvature", curvature_trigger), ("gap", gap_trigger))
        if active
    )
    return min(target, parameters.max_level), triggers


def build_cells(
    patch: SurfacePatch,
    parameters: MeshParameters,
    clearance: Callable[[SurfacePatch, np.ndarray], float],
) -> list[QuadCell]:
    parameters.validate()
    span = physical_span(patch)
    root_count = 2**parameters.min_level
    leaves: list[QuadCell] = []

    def recurse(level: int, i: int, j: int) -> None:
        width = 1.0 / 2**level
        bounds = (i * width, (i + 1) * width, j * width, (j + 1) * width)
        target, triggers = _cell_target(patch, bounds, parameters, clearance, span)
        if level < target and level < parameters.max_level:
            recurse(level + 1, 2 * i, 2 * j)
            recurse(level + 1, 2 * i + 1, 2 * j)
            recurse(level + 1, 2 * i, 2 * j + 1)
            recurse(level + 1, 2 * i + 1, 2 * j + 1)
        else:
            leaves.append(QuadCell(level, i, j, target, triggers))

    for j in range(root_count):
        for i in range(root_count):
            recurse(parameters.min_level, i, j)
    return leaves


def _force_expand_cell(
    patch: SurfacePatch,
    cell: QuadCell,
    parameters: MeshParameters,
    clearance: Callable[[SurfacePatch, np.ndarray], float],
    span: float,
) -> list[QuadCell]:
    if cell.level >= parameters.max_level:
        return [cell]
    children: list[QuadCell] = []
    for di, dj in ((0, 0), (1, 0), (0, 1), (1, 1)):
        child_level = cell.level + 1
        child_i = 2 * cell.i + di
        child_j = 2 * cell.j + dj
        width = 1.0 / 2**child_level
        bounds = (
            child_i * width,
            (child_i + 1) * width,
            child_j * width,
            (child_j + 1) * width,
        )
        target, triggers = _cell_target(patch, bounds, parameters, clearance, span)
        child = QuadCell(child_level, child_i, child_j, target, triggers)
        if child.level < target and child.level < parameters.max_level:
            children.extend(
                _force_expand_cell(patch, child, parameters, clearance, span)
            )
        else:
            children.append(child)
    return children


def _face_gap_and_triggers(
    patch: SurfacePatch,
    vertices: list[np.ndarray],
    uvs: list[tuple[float, float]],
    parameters: MeshParameters,
    clearance: Callable[[SurfacePatch, np.ndarray], float],
    inherited: tuple[str, ...],
) -> tuple[float, tuple[str, ...]]:
    gaps = [float(clearance(patch, vertex)) for vertex in vertices]
    uv_center = np.mean(np.asarray(uvs, dtype=float), axis=0)
    center_point = patch.evaluate(float(uv_center[0]), float(uv_center[1]))
    center_gap = float(clearance(patch, center_point))
    gaps.append(center_gap)
    minimum_gap = min(gaps)
    triggers = set(inherited)
    if minimum_gap <= parameters.contact_gap_threshold:
        triggers.add("gap")
    metric = evaluate_point_metric(
        patch,
        float(uv_center[0]),
        float(uv_center[1]),
        parameters,
        clearance,
    )
    if metric.curvature_level > parameters.min_level:
        triggers.add("curvature")
    return minimum_gap, tuple(name for name in ("curvature", "gap") if name in triggers)


class _PointStore:
    def __init__(self) -> None:
        self.xyz: dict[tuple[float, float], np.ndarray] = {}
        self.boundary: dict[tuple[float, float], bool] = {}
        self.v_lines: dict[float, list[tuple[float, tuple[float, float]]]] = {}
        self.u_lines: dict[float, list[tuple[float, tuple[float, float]]]] = {}
        self.in_lines: set[tuple[float, float]] = set()

    def add(
        self, u: float, v: float, xyz: np.ndarray, is_boundary: bool, add_to_lines: bool = True
    ) -> tuple[float, float]:
        key = _sampling_key(u, v)
        if key not in self.xyz:
            self.xyz[key] = np.asarray(xyz, dtype=float)
            self.boundary[key] = bool(is_boundary)
        if add_to_lines and key not in self.in_lines:
            self.v_lines.setdefault(key[1], []).append((key[0], key))
            self.u_lines.setdefault(key[0], []).append((key[1], key))
            self.in_lines.add(key)
        return key

    def finalize(self) -> None:
        for entries in self.v_lines.values():
            entries.sort(key=lambda item: item[0])
        for entries in self.u_lines.values():
            entries.sort(key=lambda item: item[0])


def _segment_keys(
    store: _PointStore,
    *,
    vertical: bool,
    fixed: float,
    start: float,
    end: float,
    ascending: bool,
) -> list[tuple[float, float]]:
    fixed_key = round(float(fixed), 12)
    entries = store.v_lines.get(fixed_key) if not vertical else store.u_lines.get(fixed_key)
    if entries is None:
        return []
    values = [item[0] for item in entries]
    lo = bisect.bisect_left(values, round(float(start), 12) - 1.0e-10)
    hi = bisect.bisect_right(values, round(float(end), 12) + 1.0e-10)
    selected = [entries[index][1] for index in range(lo, hi)]
    if not ascending:
        selected.reverse()
    return selected


def _ordered_cell_polygon(store: _PointStore, cell: QuadCell) -> list[tuple[float, float]]:
    u0, u1, v0, v1 = cell.bounds
    keys: list[tuple[float, float]] = []
    keys.extend(_segment_keys(store, vertical=False, fixed=v0, start=u0, end=u1, ascending=True))
    keys.extend(_segment_keys(store, vertical=True, fixed=u1, start=v0, end=v1, ascending=True))
    keys.extend(_segment_keys(store, vertical=False, fixed=v1, start=u0, end=u1, ascending=False))
    keys.extend(_segment_keys(store, vertical=True, fixed=u0, start=v0, end=v1, ascending=False))
    ordered: list[tuple[float, float]] = []
    for key in keys:
        if not ordered or key != ordered[-1]:
            ordered.append(key)
    if len(ordered) > 1 and ordered[0] == ordered[-1]:
        ordered.pop()
    return ordered


def _face_chord_error(
    patch: SurfacePatch,
    uv: np.ndarray,
    xyz: np.ndarray,
) -> float:
    bary_samples = (
        (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0),
        (0.5, 0.5, 0.0),
        (0.5, 0.0, 0.5),
        (0.0, 0.5, 0.5),
    )
    maximum = 0.0
    for weights in bary_samples:
        parameter = weights[0] * uv[0] + weights[1] * uv[1] + weights[2] * uv[2]
        actual = patch.evaluate(float(parameter[0]), float(parameter[1]))
        linear = weights[0] * xyz[0] + weights[1] * xyz[1] + weights[2] * xyz[2]
        maximum = max(maximum, chord_error_at(actual, linear))
    return maximum


def mesh_patch(
    model: DentalModel,
    patch: SurfacePatch,
    parameters: MeshParameters,
    clearance: Callable[[SurfacePatch, np.ndarray], float],
    boundary_sets: dict[str, BoundarySampleSet],
    *,
    reuse_cells: list[QuadCell] | None = None,
) -> PatchMesh:
    parameters.validate()
    cells = reuse_cells if reuse_cells is not None else build_cells(patch, parameters, clearance)
    final_mesh: PatchMesh | None = None

    def assemble(current_cells: list[QuadCell]) -> PatchMesh:
        store = _PointStore()
        for cell in current_cells:
            u0, u1, v0, v1 = cell.bounds
            for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1)):
                xyz = patch.evaluate(u, v)
                boundary = (
                    abs(u) < 1.0e-12
                    or abs(u - 1.0) < 1.0e-12
                    or abs(v) < 1.0e-12
                    or abs(v - 1.0) < 1.0e-12
                )
                store.add(u, v, xyz, boundary, add_to_lines=True)
            center_u = 0.5 * (u0 + u1)
            center_v = 0.5 * (v0 + v1)
            store.add(
                center_u, center_v, patch.evaluate(center_u, center_v), False, add_to_lines=False
            )

        for edge, sample_set in boundary_sets.items():
            for t, xyz in zip(sample_set.params, sample_set.xyz):
                t = float(t)
                if edge == "u_min":
                    u, v = 0.0, t
                elif edge == "u_max":
                    u, v = 1.0, t
                elif edge == "v_min":
                    u, v = t, 0.0
                else:
                    u, v = t, 1.0
                store.add(u, v, xyz, True, add_to_lines=True)
        store.finalize()

        key_to_index: dict[tuple[float, float], int] = {}
        vertices: list[np.ndarray] = []
        uvs: list[tuple[float, float]] = []
        vertex_boundary: list[bool] = []

        def vertex_index(key: tuple[float, float]) -> int:
            if key in key_to_index:
                return key_to_index[key]
            index = len(vertices)
            key_to_index[key] = index
            vertices.append(store.xyz[key])
            uvs.append((float(key[0]), float(key[1])))
            vertex_boundary.append(bool(store.boundary.get(key, False)))
            return index

        faces: list[tuple[int, int, int]] = []
        face_levels: list[int] = []
        face_chords: list[float] = []
        face_triggers: list[tuple[str, ...]] = []
        face_cell_indices: list[int] = []
        face_min_gaps: list[float] = []
        for cell_index, cell in enumerate(current_cells):
            polygon = _ordered_cell_polygon(store, cell)
            if len(polygon) < 3:
                continue
            u0, u1, v0, v1 = cell.bounds
            center_key = _sampling_key(0.5 * (u0 + u1), 0.5 * (v0 + v1))
            center_index = vertex_index(center_key)
            boundary_indices = [vertex_index(key) for key in polygon]
            for index in range(len(boundary_indices)):
                a = center_index
                b = boundary_indices[index]
                c = boundary_indices[(index + 1) % len(boundary_indices)]
                if b == c:
                    continue
                p0 = vertices[a]
                p1 = vertices[b]
                p2 = vertices[c]
                if np.linalg.norm(np.cross(p1 - p0, p2 - p0)) <= 1.0e-12:
                    continue
                triangle_uv = np.asarray([uvs[a], uvs[b], uvs[c]], dtype=float)
                triangle_xyz = np.asarray([vertices[a], vertices[b], vertices[c]], dtype=float)
                min_gap, triggers = _face_gap_and_triggers(
                    patch,
                    [vertices[a], vertices[b], vertices[c]],
                    [uvs[a], uvs[b], uvs[c]],
                    parameters,
                    clearance,
                    cell.triggers,
                )
                faces.append((a, b, c))
                face_levels.append(cell.level)
                face_chords.append(_face_chord_error(patch, triangle_uv, triangle_xyz))
                face_triggers.append(triggers)
                face_cell_indices.append(cell_index)
                face_min_gaps.append(min_gap)

        return PatchMesh(
            patch_id=patch.patch_id,
            vertices=np.asarray(vertices, dtype=float),
            uvs=np.asarray(uvs, dtype=float),
            faces=np.asarray(faces, dtype=np.int64),
            face_levels=np.asarray(face_levels, dtype=np.int32),
            face_chord_errors=np.asarray(face_chords, dtype=float),
            face_triggers=face_triggers,
            face_cell_indices=np.asarray(face_cell_indices, dtype=np.int32),
            vertex_is_boundary=np.asarray(vertex_boundary, dtype=bool),
            boundary_samples=boundary_sets,
            cells=current_cells,
            edge_count=sum(3 for _ in faces) // 2,
            version=patch.version,
        )

    current_cells = list(cells)
    for _ in range(5):
        final_mesh = assemble(current_cells)
        bad_cells: set[int] = set()
        span = physical_span(patch)
        for face_index, (level, error, triggers, cell_index) in enumerate(
            zip(
                final_mesh.face_levels,
                final_mesh.face_chord_errors,
                final_mesh.face_triggers,
                final_mesh.face_cell_indices,
            )
        ):
            if error > parameters.max_chord_error:
                bad_cells.add(int(cell_index))
                continue
            if "gap" in triggers:
                triangle = final_mesh.faces[face_index]
                p0, p1, p2 = (final_mesh.vertices[index] for index in triangle)
                size = max(
                    float(np.linalg.norm(p1 - p0)),
                    float(np.linalg.norm(p2 - p1)),
                    float(np.linalg.norm(p0 - p2)),
                )
                if size > parameters.contact_cell_size_limit:
                    bad_cells.add(int(cell_index))
        if not bad_cells:
            return final_mesh
        replacement: dict[int, list[QuadCell]] = {}
        for cell_index in sorted(bad_cells):
            if current_cells[cell_index].level >= parameters.max_level:
                continue
            replacement[cell_index] = _force_expand_cell(
                patch, current_cells[cell_index], parameters, clearance, span
            )
        next_cells: list[QuadCell] = []
        for cell_index, cell in enumerate(current_cells):
            next_cells.extend(replacement.get(cell_index, [cell]))
        if len(next_cells) == len(current_cells):
            break
        current_cells = next_cells

    assert final_mesh is not None
    return final_mesh


def remesh_crown(
    model: DentalModel,
    parameters: MeshParameters,
    clearance: Callable[[SurfacePatch, np.ndarray], float],
) -> dict[str, PatchMesh]:
    boundary_sets = boundary_sample_sets(model, parameters)
    result: dict[str, PatchMesh] = {}
    for patch in sorted(model.crown_patches, key=lambda p: p.patch_id):
        result[patch.patch_id] = mesh_patch(
            model,
            patch,
            parameters,
            clearance,
            boundary_sets[patch.patch_id],
        )
    return result
