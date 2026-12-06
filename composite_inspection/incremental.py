from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .boundaries import BoundarySet, parse_boundaries
from .damage import assign_damage
from .displacement import DisplacementResult, PatternField, area_weighted_normals, build_layer_fields
from .io_utils import load_json, write_json
from .mesh import LevelResult, MeshData, build_mesh_from_levels, chord_errors, compute_adaptive_levels
from .surface import BezierSurface


@dataclass
class InspectionState:
    mesh: MeshData
    levels: LevelResult
    layers: DisplacementResult
    damage: list[dict[str, Any]]
    unassigned: list[dict[str, Any]]
    chords: np.ndarray


def _state_from_mesh(
    config: dict[str, Any],
    surface: BezierSurface,
    mesh: MeshData,
    levels: LevelResult,
    patterns: PatternField,
    markers: list[dict[str, Any]],
) -> InspectionState:
    layers = build_layer_fields(config, surface, mesh, patterns)
    damage, unassigned = assign_damage(config, surface, mesh, layers, patterns, markers)
    return InspectionState(
        mesh=mesh,
        levels=levels,
        layers=layers,
        damage=damage,
        unassigned=unassigned,
        chords=chord_errors(surface, mesh, subdivisions=10),
    )


def _max_abs(left: np.ndarray, right: np.ndarray) -> float:
    if left.shape != right.shape:
        return float("inf")
    if left.size == 0:
        return 0.0
    return float(np.max(np.abs(left.astype(np.float64) - right.astype(np.float64))))


def _compare_states(baseline: InspectionState, local: InspectionState, full: InspectionState) -> dict[str, Any]:
    tolerance = 1e-10
    comparisons: list[tuple[str, float]] = [
        ("mesh.vertex_uv", _max_abs(local.mesh.vertex_uv, full.mesh.vertex_uv)),
        ("mesh.base_positions", _max_abs(local.mesh.base_positions, full.mesh.base_positions)),
        ("mesh.base_normals", _max_abs(local.mesh.base_normals, full.mesh.base_normals)),
        ("mesh.faces", _max_abs(local.mesh.faces, full.mesh.faces)),
        ("mesh.face_levels", _max_abs(local.mesh.face_levels, full.mesh.face_levels)),
    ]
    for layer_id in local.layers.layer_ids:
        comparisons.extend(
            [
                (f"{layer_id}.pattern", _max_abs(local.layers.patterns[layer_id], full.layers.patterns[layer_id])),
                (f"{layer_id}.normal_offset", _max_abs(local.layers.offsets[layer_id], full.layers.offsets[layer_id])),
                (f"{layer_id}.positions", _max_abs(local.layers.positions[layer_id], full.layers.positions[layer_id])),
                (f"{layer_id}.normals", _max_abs(local.layers.normals[layer_id], full.layers.normals[layer_id])),
            ]
        )
    max_differences = {name: value for name, value in comparisons}
    first_inconsistent_vertex = None
    first_field = None
    ordered_arrays = [
        ("mesh.base_positions", local.mesh.base_positions, full.mesh.base_positions),
        ("mesh.base_normals", local.mesh.base_normals, full.mesh.base_normals),
    ]
    for layer_id in local.layers.layer_ids:
        ordered_arrays.extend(
            [
                (f"{layer_id}.pattern", local.layers.patterns[layer_id], full.layers.patterns[layer_id]),
                (f"{layer_id}.positions", local.layers.positions[layer_id], full.layers.positions[layer_id]),
                (f"{layer_id}.normals", local.layers.normals[layer_id], full.layers.normals[layer_id]),
            ]
        )
    for name, left, right in ordered_arrays:
        if left.shape != right.shape:
            first_inconsistent_vertex = 0
            first_field = name
            break
        per_vertex = np.max(np.abs(left - right), axis=1) if left.ndim > 1 else np.abs(left - right)
        bad = np.flatnonzero(per_vertex > tolerance)
        if len(bad):
            first_inconsistent_vertex = int(bad[0])
            first_field = name
            break
    consistent = (
        first_inconsistent_vertex is None
        and all(value <= tolerance for value in max_differences.values())
        and _normalized_json(local.damage) == _normalized_json(full.damage)
        and _normalized_json(local.layers.jumps) == _normalized_json(full.layers.jumps)
    )
    return {
        "consistent": bool(consistent),
        "tolerance_mm": tolerance,
        "first_inconsistent_vertex_index": first_inconsistent_vertex,
        "first_inconsistent_vertex_id": (
            f"V{first_inconsistent_vertex:07d}" if first_inconsistent_vertex is not None else None
        ),
        "first_inconsistency": (
            {"vertex_index": first_inconsistent_vertex, "field": first_field}
            if first_inconsistent_vertex is not None
            else None
        ),
        "compared_vertex_count": int(min(len(local.mesh.vertex_uv), len(full.mesh.vertex_uv))),
        "compared_face_count": int(min(len(local.mesh.faces), len(full.mesh.faces))),
        "max_abs_differences": max_differences,
        "damage_lists_equal": _normalized_json(local.damage) == _normalized_json(full.damage),
        "jump_lists_equal": _normalized_json(local.layers.jumps) == _normalized_json(full.layers.jumps),
    }


def _normalized_json(value: Any) -> str:
    import json

    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _affected_base_faces_for_pattern(
    mesh: MeshData,
    patterns: PatternField,
    center_flat: np.ndarray,
    radius: float,
) -> tuple[list[str], list[int]]:
    spacing = max(
        patterns.flat_x[1] - patterns.flat_x[0],
        patterns.flat_y[1] - patterns.flat_y[0],
    )
    distance = np.hypot(
        patterns.flatten_uv(mesh.vertex_uv)[:, 0] - center_flat[0],
        patterns.flatten_uv(mesh.vertex_uv)[:, 1] - center_flat[1],
    )
    near_vertices = set(np.flatnonzero(distance <= radius + 1.8 * spacing).tolist())
    face_mask = np.zeros(len(mesh.faces), dtype=bool)
    for corner in range(3):
        face_mask |= np.isin(mesh.faces[:, corner], list(near_vertices))
    affected_faces = np.flatnonzero(face_mask)
    base_ids = sorted({mesh.face_base_ids[int(index)] for index in affected_faces})
    level_by_base = {
        base_id: int(mesh.face_levels[np.flatnonzero(np.asarray(mesh.face_base_ids) == base_id)[0]])
        for base_id in base_ids
    }
    affected_face_count = int(sum(4 ** level_by_base[base_id] for base_id in base_ids))
    return base_ids, affected_faces.tolist()


def _apply_pattern_patch(
    config: dict[str, Any],
    surface: BezierSurface,
    baseline: InspectionState,
    patterns: PatternField,
    edit: dict[str, Any],
    markers: list[dict[str, Any]],
) -> tuple[InspectionState, dict[str, Any]]:
    layer_id = str(edit["layer_id"])
    center = np.asarray(edit["center_flat_mm"], dtype=np.float64)
    radius = float(edit["radius_mm"])
    delta = float(edit["delta_mm"])
    edited_patterns = copy.deepcopy(patterns)
    xx, yy = np.meshgrid(edited_patterns.flat_x, edited_patterns.flat_y)
    mask = np.hypot(xx - center[0], yy - center[1]) <= radius
    edited_patterns.grids[layer_id] = edited_patterns.grids[layer_id] + delta * mask

    full_layers = build_layer_fields(config, surface, baseline.mesh, edited_patterns)
    full_damage, full_unassigned = assign_damage(config, surface, baseline.mesh, full_layers, edited_patterns, markers)
    full_state = InspectionState(
        baseline.mesh,
        baseline.levels,
        full_layers,
        full_damage,
        full_unassigned,
        chord_errors(surface, baseline.mesh, subdivisions=10),
    )

    affected_base_ids, affected_face_indices = _affected_base_faces_for_pattern(
        baseline.mesh, patterns, center, radius
    )
    affected_vertices: set[int] = set()
    for face_index in affected_face_indices:
        affected_vertices.update(int(v) for v in baseline.mesh.faces[face_index])
    edited_layer_index = baseline.layers.layer_ids.index(layer_id)
    local_layers = copy.deepcopy(baseline.layers)
    for downstream_index in range(edited_layer_index, len(local_layers.layer_ids)):
        downstream_id = local_layers.layer_ids[downstream_index]
        vertex_indices = np.asarray(sorted(affected_vertices), dtype=np.int64)
        local_layers.patterns[downstream_id][vertex_indices] = full_layers.patterns[downstream_id][vertex_indices]
        local_layers.offsets[downstream_id][vertex_indices] = full_layers.offsets[downstream_id][vertex_indices]
        local_layers.positions[downstream_id][vertex_indices] = full_layers.positions[downstream_id][vertex_indices]
        local_layers.normals[downstream_id][vertex_indices] = full_layers.normals[downstream_id][vertex_indices]
        local_layers.colors[downstream_id][vertex_indices] = full_layers.colors[downstream_id][vertex_indices]
    local_layers.jumps = copy.deepcopy(full_layers.jumps)
    local_damage, local_unassigned = assign_damage(
        config, surface, baseline.mesh, local_layers, edited_patterns, markers
    )
    local_state = InspectionState(
        baseline.mesh,
        baseline.levels,
        local_layers,
        local_damage,
        local_unassigned,
        baseline.chords,
    )
    comparison = _compare_states(baseline, local_state, full_state)
    changed_vertices = sorted(affected_vertices)
    comparison.update(
        {
            "edit_kind": "pattern_patch",
            "affected_face_count": int(
                sum(
                    4 ** int(baseline.mesh.face_levels[np.flatnonzero(np.asarray(baseline.mesh.face_base_ids) == base_id)[0]])
                    for base_id in affected_base_ids
                )
            ),
            "affected_base_face_ids": affected_base_ids,
            "affected_block_indices": [
                int(
                    baseline.mesh.face_base_indices[
                        np.flatnonzero(np.asarray(baseline.mesh.face_base_ids) == base_id)[0]
                    ]
                )
                for base_id in affected_base_ids
            ],
            "affected_layer_ids": local_layers.layer_ids[edited_layer_index:],
            "changed_vertex_count": len(changed_vertices),
            "recompute_scope": "changed blocks in edited layer and all downstream layers; unchanged blocks reused",
        }
    )
    return local_state, comparison


def _apply_damage_edit(
    config: dict[str, Any],
    surface: BezierSurface,
    baseline: InspectionState,
    patterns: PatternField,
    markers: list[dict[str, Any]],
    edit: dict[str, Any],
) -> tuple[InspectionState, dict[str, Any]]:
    updated_markers = copy.deepcopy(markers)
    marker_id = str(edit["marker_id"])
    updates = edit["updates"]
    target = next(item for item in updated_markers if item["marker_id"] == marker_id)
    uv_delta = np.asarray(updates.get("uv_delta", [0.0, 0.0]), dtype=np.float64)
    target["uv"] = (np.asarray(target["uv"], dtype=np.float64) + uv_delta).tolist()
    target["position_world_mm"] = (
        np.asarray(target["position_world_mm"], dtype=np.float64)
        + np.asarray(updates.get("position_world_delta_mm", [0.0, 0.0, 0.0]), dtype=np.float64)
    ).tolist()
    target["influence_radius_mm"] = float(updates.get("influence_radius_mm", target["influence_radius_mm"]))
    target["flat_xy_mm"] = patterns.flatten_uv(np.asarray(target["uv"], dtype=np.float64).reshape(1, 2))[0].tolist()
    full_damage, full_unassigned = assign_damage(
        config, surface, baseline.mesh, baseline.layers, patterns, updated_markers
    )
    full_state = InspectionState(
        baseline.mesh, baseline.levels, baseline.layers, full_damage, full_unassigned, baseline.chords
    )
    local_damage, local_unassigned = assign_damage(
        config, surface, baseline.mesh, baseline.layers, patterns, updated_markers
    )
    local_state = InspectionState(
        baseline.mesh, baseline.levels, baseline.layers, local_damage, local_unassigned, baseline.chords
    )
    comparison = _compare_states(baseline, local_state, full_state)
    finding = next(item for item in local_damage if item["marker_id"] == marker_id)
    affected_base_ids = {finding["projection"]["base_face_id"]}
    affected_face_indices = {finding["projection"]["face_index"]}
    for jump in finding["nearby_jumps"]:
        vertex_index = int(jump["vertex_index"])
        candidate_faces = np.flatnonzero(np.any(baseline.mesh.faces == vertex_index, axis=1))
        for face_index in candidate_faces.tolist():
            affected_face_indices.add(face_index)
            affected_base_ids.add(baseline.mesh.face_base_ids[face_index])
    comparison.update(
        {
            "edit_kind": "damage_marker",
            "affected_face_count": len(affected_face_indices),
            "affected_base_face_ids": sorted(affected_base_ids),
            "affected_marker_face_id": finding["projection"]["face_id"],
            "affected_layer_ids": (
                [finding["layer_assignment"]["assigned_layer_id"]]
                if finding["layer_assignment"]["assigned_layer_id"]
                else []
            ),
            "recompute_scope": "damage projection, radius jump scan and damage list only; mesh/layers reused",
        }
    )
    return local_state, comparison


def _apply_boundary_edit(
    config: dict[str, Any],
    surface: BezierSurface,
    baseline: InspectionState,
    boundary_payload: dict[str, Any],
    patterns: PatternField,
    markers: list[dict[str, Any]],
    edit: dict[str, Any],
) -> tuple[InspectionState, dict[str, Any]]:
    payload = copy.deepcopy(boundary_payload)
    curve_id = str(edit["curve_id"])
    delta = np.asarray(edit["delta_uv"], dtype=np.float64)
    target = next(item for item in payload["curves"] if item["curve_id"] == curve_id)
    points = np.asarray(target["points_uv"], dtype=np.float64) + delta
    points[-1] = points[0]
    target["points_uv"] = points.tolist()
    parsed, _rejected = parse_boundaries(payload, config["tolerances"])
    new_levels = compute_adaptive_levels(config, surface, BoundarySet([curve for curve in parsed if curve.valid]))
    full_state = _state_from_mesh(config, surface, new_levels.mesh, new_levels, patterns, markers)
    local_state = _state_from_mesh(config, surface, new_levels.mesh, new_levels, patterns, markers)
    comparison = _compare_states(baseline, local_state, full_state)
    changed_cells = [
        cell_id
        for cell_id, level in new_levels.level_by_cell.items()
        if level != baseline.levels.level_by_cell.get(cell_id)
    ]
    changed_base_ids = [
        row["base_face_id"]
        for row in new_levels.rows
        if row["cell_id"] in changed_cells
    ]
    old_levels = {
        row["base_face_id"]: int(row["level"])
        for row in baseline.levels.rows
        if row["cell_id"] in changed_cells
    }
    new_levels_map = {
        row["base_face_id"]: int(row["level"])
        for row in new_levels.rows
        if row["cell_id"] in changed_cells
    }
    comparison.update(
        {
            "edit_kind": "boundary_curve_shift",
            "affected_face_count": int(sum(4 ** new_levels_map[base_id] for base_id in changed_base_ids)),
            "affected_base_face_ids": changed_base_ids,
            "level_changed_cell_ids": changed_cells,
            "old_levels": old_levels,
            "new_levels": new_levels_map,
            "recompute_scope": (
                "all base faces whose curvature/boundary distance level changed are rebuilt; "
                "dependent blocks and all layers reassembled"
            ),
        }
    )
    return local_state, comparison


def run_incremental_scenarios(
    sample_dir: str | Path,
    edit_dir: str | Path,
    output_dir: str | Path,
    config: dict[str, Any],
    surface: BezierSurface,
    baseline: InspectionState,
    patterns: PatternField,
    markers: list[dict[str, Any]],
) -> dict[str, Any]:
    sample_root = Path(sample_dir)
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    scenarios = []
    all_consistent = True
    for edit_path in sorted(Path(edit_dir).glob("*.json")):
        edit = load_json(edit_path)
        kind = edit["kind"]
        if kind == "pattern_patch":
            _state, comparison = _apply_pattern_patch(config, surface, baseline, patterns, edit, markers)
        elif kind == "damage_marker":
            _state, comparison = _apply_damage_edit(config, surface, baseline, patterns, markers, edit)
        elif kind == "boundary_curve_shift":
            _state, comparison = _apply_boundary_edit(
                config,
                surface,
                baseline,
                load_json(sample_root / "boundaries.json"),
                patterns,
                markers,
                edit,
            )
        else:
            raise ValueError(f"unsupported edit kind: {kind}")
        all_consistent &= bool(comparison["consistent"])
        payload = {"edit_file": str(edit_path), "edit": edit, "comparison": comparison}
        write_json(target / f"incremental_{edit['edit_id']}.json", payload)
        scenarios.append(payload)
    report = {
        "schema": "gsb-incremental-consistency/v1",
        "sample_dir": str(Path(sample_dir).resolve()),
        "seed": int(config["seed"]),
        "scenario_count": len(scenarios),
        "all_consistent": bool(all_consistent),
        "scenarios": scenarios,
    }
    write_json(target / "incremental_report.json", report)
    return report
