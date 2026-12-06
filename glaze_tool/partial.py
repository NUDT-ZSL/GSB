"""Dependency-closure partial regeneration and full-regeneration comparison."""

from __future__ import annotations

from typing import Any

import numpy as np

from .dependency import build_dependency_weights, weighted_vertex_delta
from .errors import (
    BusinessError,
    E_INCOMPATIBLE_CURVE,
    E_INCOMPATIBLE_FORMULA,
    E_NO_CONDITION_CHANGE,
)
from .generation import generate_surface
from .shape import Mesh

CHANGE_EPS = 1e-12


def _same_oxide_order(base: dict[str, Any], new: dict[str, Any]) -> None:
    if list(base["oxide_order"]) != list(new["oxide_order"]):
        raise BusinessError(
            E_INCOMPATIBLE_FORMULA,
            "Partial regeneration requires the same oxide order",
            {"base": list(base["oxide_order"]), "new": list(new["oxide_order"])},
        )


def _temperature_changes(
    base: dict[str, Any], new: dict[str, Any]
) -> tuple[list[int], list[dict[str, Any]]]:
    base_temps = np.asarray(base["temperature_values"], dtype=np.float64)
    new_temps = np.asarray(new["temperature_values"], dtype=np.float64)
    if base_temps.shape != new_temps.shape:
        raise BusinessError(
            E_INCOMPATIBLE_CURVE,
            "Partial regeneration requires the same equal-spaced temperature grid",
            {"base_shape": list(base_temps.shape), "new_shape": list(new_temps.shape)},
        )
    changed_samples = [
        index
        for index, (old, current) in enumerate(zip(base_temps, new_temps))
        if abs(float(current) - float(old)) > 1e-9
    ]

    base_original = base["curve"].get("original_temperatures", [])
    new_original = new["curve"].get("original_temperatures", [])
    changed_points: list[dict[str, Any]] = []
    if len(base_original) == len(new_original):
        times = new["curve"].get("original_times", [])
        for index, (old, current) in enumerate(zip(base_original, new_original)):
            if abs(float(current) - float(old)) > 1e-9:
                lower = float(times[index - 1]) if index > 0 else float(times[index])
                upper = (
                    float(times[index + 1])
                    if index + 1 < len(times)
                    else float(times[index])
                )
                changed_points.append(
                    {
                        "point_index": index,
                        "time": float(times[index]),
                        "old_temperature": float(old),
                        "new_temperature": float(current),
                        "affected_time_range": [lower, upper],
                    }
                )
    return changed_samples, changed_points


def _expand_topology(mesh: Mesh, seeds: set[int], radius: int) -> set[int]:
    visited = set(seeds)
    frontier = set(seeds)
    for _ in range(max(0, int(radius))):
        next_frontier: set[int] = set()
        for vertex in frontier:
            for neighbor in mesh.adjacency[vertex]:
                if neighbor not in visited:
                    next_frontier.add(neighbor)
        visited.update(next_frontier)
        frontier = next_frontier
    return visited


def partial_regenerate(
    base_condition: dict[str, Any],
    new_condition: dict[str, Any],
    mesh: Mesh,
    shape_params_payload: Any,
    seed: int,
    steps: int,
    topology_radius: int = 1,
) -> dict[str, Any]:
    _same_oxide_order(base_condition, new_condition)
    weights = build_dependency_weights(base_condition, mesh)

    changed_oxides: list[dict[str, Any]] = []
    changed_oxide_indices: list[int] = []
    comp_deltas: list[float] = []
    for index, oxide in enumerate(base_condition["oxide_order"]):
        old = float(base_condition["raw_mass_parts"][oxide])
        current = float(new_condition["raw_mass_parts"][oxide])
        comp_deltas.append(current - old)
        if abs(current - old) > CHANGE_EPS:
            changed_oxide_indices.append(index)
            changed_oxides.append(
                {
                    "oxide": oxide,
                    "old_mass_parts": old,
                    "new_mass_parts": current,
                    "delta_mass_parts": current - old,
                    "source_path": f"oxides.{oxide}",
                }
            )

    changed_samples, changed_curve_points = _temperature_changes(
        base_condition, new_condition
    )
    if not changed_oxides and not changed_samples:
        raise BusinessError(
            E_NO_CONDITION_CHANGE,
            "No oxide mass part or firing temperature changed",
            {},
        )

    seed_vertices: set[int] = set()
    if changed_oxide_indices:
        comp_delta = weighted_vertex_delta(
            weights["composition"],
            changed_oxide_indices,
            np.asarray(comp_deltas, dtype=np.float64),
        )
        seed_vertices.update(np.flatnonzero(comp_delta > 1e-10).tolist())
    if changed_samples:
        temp_delta = weighted_vertex_delta(
            weights["temperature"],
            changed_samples,
            np.asarray(new_condition["temperature_values"], dtype=np.float64)
            - np.asarray(base_condition["temperature_values"], dtype=np.float64),
        )
        seed_vertices.update(np.flatnonzero(temp_delta > 1e-10).tolist())
    if not seed_vertices:
        raise BusinessError(
            E_NO_CONDITION_CHANGE,
            "Changed fields have zero dependency weight on this mesh",
            {"changed_samples": changed_samples},
        )

    closure_vertices = _expand_topology(mesh, seed_vertices, topology_radius)
    closure_array = np.asarray(sorted(closure_vertices), dtype=np.int64)
    closure_mask = np.zeros(mesh.vertex_count, dtype=bool)
    closure_mask[closure_array] = True
    closure_faces = [
        face_index
        for face_index, face in enumerate(mesh.faces)
        if any(closure_mask[int(vertex)] for vertex in face)
    ]
    boundary_vertices: list[int] = []
    for vertex in sorted(closure_vertices):
        neighbors = mesh.adjacency[vertex]
        if not neighbors or any(not closure_mask[neighbor] for neighbor in neighbors):
            boundary_vertices.append(vertex)

    base_full = generate_surface(
        base_condition, mesh, shape_params_payload, seed, steps
    )
    new_full = generate_surface(
        new_condition, mesh, shape_params_payload, seed, steps
    )
    local_new = generate_surface(
        new_condition,
        mesh,
        shape_params_payload,
        seed,
        steps,
        vertex_mask=closure_mask,
    )
    local_colors = base_full["colors"].copy()
    local_colors[closure_mask] = local_new["colors"][closure_mask]

    outside_original_indices = np.flatnonzero(~closure_mask)
    outside_mismatch_local = np.flatnonzero(
        np.any(
            local_colors[~closure_mask] != new_full["colors"][~closure_mask],
            axis=1,
        )
    )
    outside_mismatch = outside_original_indices[outside_mismatch_local]
    global_mismatch = np.flatnonzero(np.any(local_colors != new_full["colors"], axis=1))
    color_changed = np.flatnonzero(
        np.any(base_full["colors"] != new_full["colors"], axis=1)
    )
    max_outside_delta = 0
    if outside_mismatch.size == 0 and outside_original_indices.size:
        max_outside_delta = int(
            np.max(
                np.abs(
                    local_colors[outside_original_indices].astype(np.int64)
                    - new_full["colors"][outside_original_indices].astype(np.int64)
                )
            )
        )

    return {
        "schema": "glaze-partial-regeneration/v1",
        "changed_fields": {
            "oxides": changed_oxides,
            "temperature": {
                "changed_point_indices": [
                    item["point_index"] for item in changed_curve_points
                ],
                "points": changed_curve_points,
                "changed_sample_indices": changed_samples,
            },
        },
        "dependency_closure": {
            "seed_vertices": sorted(seed_vertices),
            "regenerated_vertices": sorted(closure_vertices),
            "regenerated_faces": closure_faces,
            "topology_radius": int(topology_radius),
            "boundary_vertices": boundary_vertices,
            "vertex_count": len(closure_vertices),
            "face_count": len(closure_faces),
        },
        "difference_report": {
            "outside_vertex_count": int(outside_original_indices.size),
            "outside_bitwise_equal": bool(outside_mismatch.size == 0),
            "outside_mismatch_vertices": outside_mismatch.tolist(),
            "all_vertices_bitwise_equal": bool(global_mismatch.size == 0),
            "all_mismatch_vertices": global_mismatch.tolist(),
            "actual_color_changed_vertex_count": int(color_changed.size),
            "actual_color_changed_vertices": color_changed.tolist(),
            "boundary_vertices": boundary_vertices,
            "max_outside_channel_delta": max_outside_delta,
        },
        "base_full": base_full,
        "new_full": new_full,
        "local_new": local_new,
        "local_colors": local_colors,
    }

