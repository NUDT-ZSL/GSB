from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .boundaries import BoundarySet
from .surface import BezierSurface


@dataclass
class MeshData:
    vertex_uv: np.ndarray
    base_positions: np.ndarray
    base_normals: np.ndarray
    faces: np.ndarray
    face_levels: np.ndarray
    face_base_ids: list[str]
    face_cell_ids: list[str]
    face_base_indices: np.ndarray


@dataclass
class LevelResult:
    rows: list[dict[str, Any]]
    level_by_base_face: np.ndarray
    level_by_cell: dict[str, int]
    chord_refinement_log: list[dict[str, Any]]
    mesh: MeshData


def _curvature_level(curvature: float) -> int:
    if curvature >= 0.010:
        return 3
    if curvature >= 0.004:
        return 2
    if curvature >= 0.001:
        return 1
    return 0


def _boundary_level(distance: float, levels: list[dict[str, Any]]) -> int:
    for item in levels:
        if distance <= float(item["max_parameter_distance"]):
            return int(item["level"])
    return 0


def _cell_samples(u0: float, u1: float, v0: float, v1: float, count: int) -> np.ndarray:
    u = np.linspace(u0, u1, count)
    v = np.linspace(v0, v1, count)
    vv, uu = np.meshgrid(v, u, indexing="ij")
    return np.column_stack([uu.ravel(), vv.ravel()])


def _sub_triangles(a: np.ndarray, b: np.ndarray, c: np.ndarray, level: int):
    if level == 0:
        yield a, b, c
        return
    ab = 0.5 * (a + b)
    ac = 0.5 * (a + c)
    bc = 0.5 * (b + c)
    yield from _sub_triangles(a, ab, ac, level - 1)
    yield from _sub_triangles(ab, b, bc, level - 1)
    yield from _sub_triangles(ac, bc, c, level - 1)
    yield from _sub_triangles(ab, bc, ac, level - 1)


def build_mesh_from_levels(
    surface: BezierSurface,
    config: dict[str, Any],
    level_by_base_face: np.ndarray,
) -> MeshData:
    macro_u = int(config["sampling_grid"]["macro_u_cells"])
    macro_v = int(config["sampling_grid"]["macro_v_cells"])
    max_level = int(config["subdivision"].get("max_level", 4))
    global_u_den = macro_u * (1 << max_level)
    global_v_den = macro_v * (1 << max_level)

    vertex_uv_list: list[tuple[float, float]] = []
    faces_list: list[list[int]] = []
    face_base_ids: list[str] = []
    face_cell_ids: list[str] = []
    face_base_indices: list[int] = []
    face_levels_list: list[int] = []

    base_index = 0
    for j in range(macro_v):
        for i in range(macro_u):
            u0 = i / macro_u
            u1 = (i + 1) / macro_u
            v0 = j / macro_v
            v1 = (j + 1) / macro_v
            cell_id = f"C-{j:02d}-{i:02d}"
            for orientation in ("T0", "T1"):
                base_id = f"BF-J{j:02d}-I{i:02d}-{orientation}"
                level = int(level_by_base_face[base_index])
                if orientation == "T0":
                    a = np.array([u0, v0])
                    b = np.array([u1, v0])
                    c = np.array([u1, v1])
                else:
                    a = np.array([u0, v0])
                    b = np.array([u1, v1])
                    c = np.array([u0, v1])
                local_keys: dict[tuple[int, int], int] = {}

                def vertex_id(uv: np.ndarray) -> int:
                    key = (
                        int(round(float(uv[0]) * global_u_den)),
                        int(round(float(uv[1]) * global_v_den)),
                    )
                    existing = local_keys.get(key)
                    if existing is not None:
                        return existing
                    index = len(vertex_uv_list)
                    local_keys[key] = index
                    vertex_uv_list.append((key[0] / global_u_den, key[1] / global_v_den))
                    return index

                for triangle in _sub_triangles(a, b, c, level):
                    faces_list.append([vertex_id(triangle[0]), vertex_id(triangle[1]), vertex_id(triangle[2])])
                    face_base_ids.append(base_id)
                    face_cell_ids.append(cell_id)
                    face_base_indices.append(base_index)
                    face_levels_list.append(level)
                base_index += 1

    vertex_uv = np.asarray(vertex_uv_list, dtype=np.float64)
    faces = np.asarray(faces_list, dtype=np.int64)
    face_levels = np.asarray(face_levels_list, dtype=np.int64)
    base_positions = surface.evaluate(vertex_uv)
    base_normals = surface.normals(vertex_uv)
    return MeshData(
        vertex_uv=vertex_uv,
        base_positions=base_positions,
        base_normals=base_normals,
        faces=faces,
        face_levels=face_levels,
        face_base_ids=face_base_ids,
        face_cell_ids=face_cell_ids,
        face_base_indices=np.asarray(face_base_indices, dtype=np.int64),
    )


def chord_errors(surface: BezierSurface, mesh: MeshData, subdivisions: int = 10) -> np.ndarray:
    count = int(subdivisions)
    weights_list: list[list[float]] = []
    for i in range(count + 1):
        for j in range(count + 1 - i):
            weights_list.append([i / count, j / count, 1.0 - (i + j) / count])
    weights = np.asarray(weights_list, dtype=np.float64)
    vertex_uv = mesh.vertex_uv[mesh.faces]
    sample_uv = np.einsum("ki,fij->fkj", weights, vertex_uv)
    face_count, sample_count, _ = sample_uv.shape
    surface_points = surface.evaluate(sample_uv.reshape(-1, 2)).reshape(face_count, sample_count, 3)
    planar_points = np.einsum("ki,fij->fkj", weights, mesh.base_positions[mesh.faces])
    return np.linalg.norm(surface_points - planar_points, axis=2).max(axis=1)


def compute_adaptive_levels(config: dict[str, Any], surface: BezierSurface, boundaries: BoundarySet) -> LevelResult:
    macro_u = int(config["sampling_grid"]["macro_u_cells"])
    macro_v = int(config["sampling_grid"]["macro_v_cells"])
    thresholds = config["subdivision"]["boundary_distance_levels"]
    max_level = int(config["subdivision"].get("max_level", 4))
    chord_tolerance = float(config["tolerances"]["chord_error_mm"])

    cell_rows: list[dict[str, Any]] = []
    level_by_cell: dict[str, int] = {}
    base_levels_initial = np.zeros(macro_u * macro_v * 2, dtype=np.int64)
    base_index = 0
    for j in range(macro_v):
        for i in range(macro_u):
            u0 = i / macro_u
            u1 = (i + 1) / macro_u
            v0 = j / macro_v
            v1 = (j + 1) / macro_v
            cell_id = f"C-{j:02d}-{i:02d}"
            curvature_samples = _cell_samples(u0, u1, v0, v1, 3)
            _k1, _k2, curvature_values, _mean, _gaussian = surface.curvatures(curvature_samples)
            curvature_max = float(np.max(curvature_values))
            distance_samples = _cell_samples(u0, u1, v0, v1, 5)
            boundary_distance_sample_min = float(boundaries.min_distance_samples(distance_samples))
            passing = boundaries.passes_cell(u0, u1, v0, v1)
            boundary_distance_used = 0.0 if passing else boundary_distance_sample_min
            curvature_level = _curvature_level(curvature_max)
            boundary_level = _boundary_level(boundary_distance_used, thresholds)
            raw_level = max(curvature_level, boundary_level)
            if passing:
                raw_level = max(raw_level, max_level)
            level = min(max_level, raw_level)
            level_by_cell[cell_id] = level
            cell_rows.append(
                {
                    "cell_id": cell_id,
                    "cell_row": j,
                    "cell_col": i,
                    "u_range": [u0, u1],
                    "v_range": [v0, v1],
                    "curvature_max": curvature_max,
                    "boundary_distance_sample_min": boundary_distance_sample_min,
                    "boundary_distance_used": boundary_distance_used,
                    "curve_passes": bool(passing),
                    "passing_curve_ids": passing,
                    "curvature_level": curvature_level,
                    "boundary_level": boundary_level,
                    "base_level": level,
                }
            )
            base_levels_initial[base_index] = level
            base_levels_initial[base_index + 1] = level
            base_index += 2

    adjacency_boosts: dict[str, int] = {}
    for j in range(macro_v):
        for i in range(macro_u):
            row = cell_rows[j * macro_u + i]
            if not row["curve_passes"]:
                continue
            neighbors = []
            for dj, di in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nj, ni = j + dj, i + di
                if 0 <= nj < macro_v and 0 <= ni < macro_u:
                    neighbors.append(level_by_cell[f"C-{nj:02d}-{ni:02d}"])
            wanted = max([row["base_level"]] + neighbors)
            if wanted > row["base_level"]:
                adjacency_boosts[row["cell_id"]] = wanted - row["base_level"]
                row["base_level"] = wanted
                level_by_cell[row["cell_id"]] = wanted
                first = (j * macro_u + i) * 2
                base_levels_initial[first : first + 2] = wanted

    levels = base_levels_initial.copy()
    chord_log: list[dict[str, Any]] = []
    final_mesh = None
    for refinement_round in range(1, max_level + 1):
        mesh = build_mesh_from_levels(surface, config, levels)
        chords = chord_errors(surface, mesh, subdivisions=10)
        violations = np.flatnonzero(chords > chord_tolerance + 1e-15)
        if not len(violations):
            final_mesh = mesh
            break
        changed: set[str] = set()
        old_levels_snapshot = {cell_id: level for cell_id, level in level_by_cell.items()}
        grouped_violations: dict[str, int] = {}
        for face_index in violations.tolist():
            base_face_id = mesh.face_base_ids[face_index]
            existing = grouped_violations.get(base_face_id)
            if existing is None or chords[face_index] > chords[existing]:
                grouped_violations[base_face_id] = face_index
        for face_index in grouped_violations.values():
            cell_id = mesh.face_cell_ids[face_index]
            old_level = old_levels_snapshot[cell_id]
            if old_level >= max_level:
                continue
            new_level = old_level + 1
            if cell_id not in changed:
                changed.add(cell_id)
                level_by_cell[cell_id] = new_level
                row_index = (int(cell_id[2:4]) * macro_u + int(cell_id[5:7])) * 2
                levels[row_index : row_index + 2] = new_level
            chord_log.append(
                {
                    "round": refinement_round,
                    "cell_id": cell_id,
                    "base_face_id": mesh.face_base_ids[face_index],
                    "offending_face_id": f"F{face_index:07d}",
                    "old_level": old_level,
                    "new_level": new_level,
                    "max_chord_error_mm": float(chords[face_index]),
                }
            )
        if not changed:
            final_mesh = mesh
            break
    if final_mesh is None:
        final_mesh = build_mesh_from_levels(surface, config, levels)

    rows: list[dict[str, Any]] = []
    for j in range(macro_v):
        for i in range(macro_u):
            cell = cell_rows[j * macro_u + i]
            final_level = int(level_by_cell[cell["cell_id"]])
            boost = final_level - int(cell["base_level"])
            for orientation in ("T0", "T1"):
                if orientation == "T0":
                    triangle_uv = [
                        [cell["u_range"][0], cell["v_range"][0]],
                        [cell["u_range"][1], cell["v_range"][0]],
                        [cell["u_range"][1], cell["v_range"][1]],
                    ]
                else:
                    triangle_uv = [
                        [cell["u_range"][0], cell["v_range"][0]],
                        [cell["u_range"][1], cell["v_range"][1]],
                        [cell["u_range"][0], cell["v_range"][1]],
                    ]
                trigger = ""
                if boost > 0:
                    trigger = "chord_closure"
                elif cell["curve_passes"]:
                    trigger = "curvature_boundary"
                rows.append(
                    {
                        "base_face_id": f"BF-J{j:02d}-I{i:02d}-{orientation}",
                        "cell_id": cell["cell_id"],
                        "cell_row": j,
                        "cell_col": i,
                        "orientation": orientation,
                        "level": final_level,
                        "curvature_max": cell["curvature_max"],
                        "boundary_distance_sample_min": cell["boundary_distance_sample_min"],
                        "boundary_distance_used": cell["boundary_distance_used"],
                        "curve_passes": cell["curve_passes"],
                        "passing_curve_ids": cell["passing_curve_ids"],
                        "curvature_level": cell["curvature_level"],
                        "boundary_level": cell["boundary_level"],
                        "adjacency_boost": adjacency_boosts.get(cell["cell_id"], 0),
                        "chord_refinement_boost": boost,
                        "final_trigger": trigger,
                        "u_range": cell["u_range"],
                        "v_range": cell["v_range"],
                        "triangle_uv": triangle_uv,
                    }
                )

    return LevelResult(
        rows=rows,
        level_by_base_face=levels,
        level_by_cell=level_by_cell,
        chord_refinement_log=chord_log,
        mesh=final_mesh,
    )


def level_aggregate(face_levels: np.ndarray, errors: np.ndarray) -> list[dict[str, Any]]:
    output = []
    levels = sorted(int(value) for value in np.unique(face_levels))
    for level in range(int(max(levels, default=0)) + 1):
        mask = face_levels == level
        count = int(mask.sum())
        if count:
            values = errors[mask]
            output.append(
                {
                    "level": level,
                    "face_count": count,
                    "mean_chord_error_mm": float(np.mean(values)),
                    "max_chord_error_mm": float(np.max(values)),
                    "rms_chord_error_mm": float(np.sqrt(np.mean(values**2))),
                }
            )
        else:
            output.append(
                {
                    "level": level,
                    "face_count": 0,
                    "mean_chord_error_mm": 0.0,
                    "max_chord_error_mm": 0.0,
                    "rms_chord_error_mm": 0.0,
                }
            )
    return output
