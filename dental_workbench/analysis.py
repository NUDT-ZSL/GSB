from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .clearance import nearest_on_neighbor
from .geometry import CombinedMesh, combine_patch_meshes, detect_self_intersections, mesh_hash
from .mesher import PatchMesh
from .model import DentalModel, MeshParameters


TRIGGER_ORDER = ("curvature", "gap")


@dataclass
class MeshAnalysis:
    combined: CombinedMesh
    vertex_records: list[dict[str, Any]]
    face_records: list[dict[str, Any]]
    face_min_gap: np.ndarray
    face_max_curvature: np.ndarray
    face_max_edge: np.ndarray
    chord_violations: list[dict[str, Any]]
    self_intersections: list[dict[str, Any]]
    clearance_face_violations: list[dict[str, Any]]
    clearance_regions: list[dict[str, Any]]
    noise_penetration_faces: list[dict[str, Any]]
    near_zero_faces: list[dict[str, Any]]


def _face_area(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    return float(0.5 * np.linalg.norm(np.cross(b - a, c - a)))


def _region_direction(records: list[dict[str, Any]], face_keys: set[tuple[str, int]]) -> tuple[float, float, float]:
    selected = [
        record
        for record in records
        if (record["patch_id"], record["face_id"]) in face_keys and record["direction"] is not None
    ]
    if not selected:
        return (0.0, 0.0, 0.0)
    best = min(selected, key=lambda record: record["min_gap"])
    return tuple(float(x) for x in best["direction"])  # type: ignore[return-value]


def _group_clearance_regions(
    combined: CombinedMesh,
    significant_faces: set[int],
    face_records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    parent = {face: face for face in significant_faces}

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(first: int, second: int) -> None:
        a, b = find(first), find(second)
        if a != b:
            parent[max(a, b)] = min(a, b)

    edge_faces: dict[tuple[int, int], list[int]] = {}
    for face_index in sorted(significant_faces):
        vertices = combined.faces[face_index]
        for i in range(3):
            a, b = int(vertices[i]), int(vertices[(i + 1) % 3])
            edge = (min(a, b), max(a, b))
            edge_faces.setdefault(edge, []).append(face_index)
    for faces in edge_faces.values():
        for index in range(1, len(faces)):
            union(faces[0], faces[index])
    groups: dict[int, set[int]] = {}
    for face in significant_faces:
        groups.setdefault(find(face), set()).add(face)

    regions = []
    for region_index, (_, faces) in enumerate(
        sorted(groups.items(), key=lambda item: min(item[1]))
    ):
        face_keys = {
            (combined.face_sources[index][0], combined.face_sources[index][1])
            for index in faces
        }
        relevant_records = [
            record for record in face_records if (record["patch_id"], record["face_id"]) in face_keys
        ]
        minimum_record = min(relevant_records, key=lambda record: record["min_gap"]) if relevant_records else None
        area = 0.0
        for face_index in faces:
            a, b, c = combined.vertices[combined.faces[face_index]]
            area += _face_area(a, b, c)
        regions.append(
            {
                "region_id": f"gap_region_{region_index:03d}",
                "patch_ids": sorted({key[0] for key in face_keys}),
                "faces": [
                    {"patch_id": patch_id, "face_id": face_id}
                    for patch_id, face_id in sorted(face_keys)
                ],
                "face_count": len(faces),
                "area": float(area),
                "min_gap": float(minimum_record["min_gap"]) if minimum_record else 0.0,
                "direction": list(_region_direction(face_records, face_keys)),
            }
        )
    return regions


def analyze_mesh(
    model: DentalModel,
    patch_meshes: dict[str, PatchMesh],
    parameters: MeshParameters,
) -> MeshAnalysis:
    combined = combine_patch_meshes(patch_meshes)
    vertex_records: list[dict[str, Any]] = []
    patch_vertex_gap: dict[str, np.ndarray] = {}
    patch_vertex_curvature: dict[str, np.ndarray] = {}
    for patch_id in sorted(patch_meshes):
        patch = model.patches[patch_id]
        mesh = patch_meshes[patch_id]
        gaps = np.full(len(mesh.vertices), np.nan, dtype=float)
        curvatures = np.zeros(len(mesh.vertices), dtype=float)
        for local_index, (uv, point) in enumerate(zip(mesh.uvs, mesh.vertices)):
            _, _, _, k_max, _, _ = patch.curvature(float(uv[0]), float(uv[1]))
            curvatures[local_index] = abs(float(k_max))
            nearest = nearest_on_neighbor(model, patch, point)
            if nearest is None:
                vertex_records.append(
                    {
                        "patch_id": patch_id,
                        "vertex_index": local_index,
                        "global_vertex_index": int(combined.local_to_global[patch_id][local_index]),
                        "point": point.tolist(),
                        "gap": None,
                        "classification": "not_applicable",
                        "direction": None,
                        "nearest_point": None,
                    }
                )
                continue
            gap = nearest.signed_distance
            gaps[local_index] = gap
            if gap <= -parameters.numeric_noise_tolerance:
                classification = "significant_penetration"
            elif gap < 0.0:
                classification = "numeric_noise_penetration"
            elif gap <= parameters.numeric_noise_tolerance:
                classification = "near_zero"
            else:
                classification = "clear"
            vertex_records.append(
                {
                    "patch_id": patch_id,
                    "vertex_index": local_index,
                    "global_vertex_index": int(combined.local_to_global[patch_id][local_index]),
                    "point": point.tolist(),
                    "gap": float(gap),
                    "classification": classification,
                    "direction": list(nearest.direction),
                    "nearest_point": nearest.point.tolist(),
                }
            )
        patch_vertex_gap[patch_id] = gaps
        patch_vertex_curvature[patch_id] = curvatures

    face_records: list[dict[str, Any]] = []
    face_min_gap = np.full(len(combined.faces), np.nan, dtype=float)
    face_max_curvature = np.zeros(len(combined.faces), dtype=float)
    face_max_edge = np.zeros(len(combined.faces), dtype=float)
    significant_faces: set[int] = set()
    noise_faces: set[int] = set()
    near_zero_faces_set: set[int] = set()
    for global_face, (patch_id, local_face) in enumerate(combined.face_sources):
        mesh = patch_meshes[patch_id]
        patch = model.patches[patch_id]
        local_vertices = mesh.faces[local_face]
        triangle = combined.vertices[combined.faces[global_face]]
        sizes = [
            float(np.linalg.norm(triangle[1] - triangle[0])),
            float(np.linalg.norm(triangle[2] - triangle[1])),
            float(np.linalg.norm(triangle[0] - triangle[2])),
        ]
        face_max_edge[global_face] = max(sizes)
        curvature_values = patch_vertex_curvature[patch_id][local_vertices]
        face_max_curvature[global_face] = float(np.max(curvature_values))
        gap_values = patch_vertex_gap[patch_id][local_vertices]
        gap_values = gap_values[np.isfinite(gap_values)]
        minimum_gap: float | None = float(np.min(gap_values)) if len(gap_values) else None
        minimum_direction: list[float] | None = None
        if minimum_gap is not None:
            face_min_gap[global_face] = minimum_gap
            winner = int(
                local_vertices[
                    int(np.nanargmin(patch_vertex_gap[patch_id][local_vertices]))
                ]
            )
            winner_point = mesh.vertices[winner]
            nearest = nearest_on_neighbor(model, patch, winner_point)
            if nearest is not None:
                minimum_direction = list(nearest.direction)
        level = int(mesh.face_levels[local_face])
        triggers = list(mesh.face_triggers[local_face])
        if minimum_gap is not None and minimum_gap <= parameters.contact_gap_threshold and "gap" not in triggers:
            triggers.append("gap")
        record = {
            "global_face_id": global_face,
            "patch_id": patch_id,
            "face_id": int(local_face),
            "level": level,
            "chord_error": float(mesh.face_chord_errors[local_face]),
            "min_gap": minimum_gap,
            "direction": minimum_direction,
            "max_curvature": float(face_max_curvature[global_face]),
            "max_edge": float(face_max_edge[global_face]),
            "triggers": tuple(sorted(triggers, key=TRIGGER_ORDER.index)),
        }
        face_records.append(record)
        if minimum_gap is not None:
            if minimum_gap <= -parameters.numeric_noise_tolerance:
                significant_faces.add(global_face)
            elif minimum_gap < 0.0:
                noise_faces.add(global_face)
            elif minimum_gap <= parameters.numeric_noise_tolerance:
                near_zero_faces_set.add(global_face)

    chord_violations = [
        {
            "kind": "chord_error",
            "patch_id": record["patch_id"],
            "face_id": record["face_id"],
            "global_face_id": record["global_face_id"],
            "measured_chord_error": record["chord_error"],
            "max_chord_error": parameters.max_chord_error,
        }
        for record in face_records
        if record["chord_error"] > parameters.max_chord_error
    ]
    self_intersections = detect_self_intersections(combined)
    for violation in self_intersections:
        source_patch = violation["patch_id"]
        local_face = violation["face_id"]
        violation["measured_chord_error"] = float(
            patch_meshes[source_patch].face_chord_errors[local_face]
        )
        violation["max_chord_error"] = parameters.max_chord_error

    clearance_face_violations = [
        {
            "kind": "significant_penetration",
            "patch_id": record["patch_id"],
            "face_id": record["face_id"],
            "global_face_id": record["global_face_id"],
            "min_gap": record["min_gap"],
            "direction": record["direction"],
        }
        for record in face_records
        if record["global_face_id"] in significant_faces
    ]
    noise_penetration_faces = [
        {
            "kind": "numeric_noise_penetration",
            "patch_id": record["patch_id"],
            "face_id": record["face_id"],
            "global_face_id": record["global_face_id"],
            "min_gap": record["min_gap"],
            "noise_tolerance": parameters.numeric_noise_tolerance,
            "direction": record["direction"],
        }
        for record in face_records
        if record["global_face_id"] in noise_faces
    ]
    near_zero_records = [
        {
            "kind": "near_zero",
            "patch_id": record["patch_id"],
            "face_id": record["face_id"],
            "global_face_id": record["global_face_id"],
            "min_gap": record["min_gap"],
        }
        for record in face_records
        if record["global_face_id"] in near_zero_faces_set
    ]
    regions = _group_clearance_regions(combined, significant_faces, clearance_face_violations)
    return MeshAnalysis(
        combined=combined,
        vertex_records=vertex_records,
        face_records=face_records,
        face_min_gap=face_min_gap,
        face_max_curvature=face_max_curvature,
        face_max_edge=face_max_edge,
        chord_violations=chord_violations,
        self_intersections=self_intersections,
        clearance_face_violations=clearance_face_violations,
        clearance_regions=regions,
        noise_penetration_faces=noise_penetration_faces,
        near_zero_faces=near_zero_records,
    )


def summary_statistics(model: DentalModel, analysis: MeshAnalysis, parameters: MeshParameters) -> dict[str, Any]:
    combined = analysis.combined
    levels = np.concatenate(
        [mesh.face_levels for mesh in combined.patch_meshes.values()]
    ) if combined.patch_meshes else np.array([], dtype=int)
    level_values, level_counts = np.unique(levels, return_counts=True)
    level_distribution = {
        str(int(level)): {
            "face_count": int(count),
            "fraction": float(count / max(len(levels), 1)),
        }
        for level, count in zip(level_values, level_counts)
    }
    trigger_counts = {"curvature": 0, "gap": 0, "curvature+gap": 0, "none": 0}
    for record in analysis.face_records:
        triggers = set(record["triggers"])
        if "curvature" in triggers and "gap" in triggers:
            trigger_counts["curvature+gap"] += 1
        elif "curvature" in triggers:
            trigger_counts["curvature"] += 1
        elif "gap" in triggers:
            trigger_counts["gap"] += 1
        else:
            trigger_counts["none"] += 1
    contact_faces = [
        record for record in analysis.face_records if "gap" in set(record["triggers"])
    ]
    contact_size_max = max((record["max_edge"] for record in contact_faces), default=0.0)
    finite_gaps = [
        record["min_gap"]
        for record in analysis.face_records
        if record["min_gap"] is not None
    ]
    return {
        "seed": model.seed,
        "scenario": model.scenario,
        "patch_count": len(model.crown_patches),
        "vertex_count": int(len(combined.vertices)),
        "face_count": int(len(combined.faces)),
        "patch_face_counts": {
            pid: int(mesh.face_count) for pid, mesh in sorted(combined.patch_meshes.items())
        },
        "level_distribution": level_distribution,
        "max_chord_error": float(
            max((record["chord_error"] for record in analysis.face_records), default=0.0)
        ),
        "chord_tolerance": parameters.max_chord_error,
        "chord_violation_count": len(analysis.chord_violations),
        "self_intersection_count": len(analysis.self_intersections),
        "significant_penetration_face_count": len(analysis.clearance_face_violations),
        "significant_penetration_region_count": len(analysis.clearance_regions),
        "numeric_noise_penetration_face_count": len(analysis.noise_penetration_faces),
        "near_zero_face_count": len(analysis.near_zero_faces),
        "max_face_curvature": float(
            max((record["max_curvature"] for record in analysis.face_records), default=0.0)
        ),
        "min_gap": float(min(finite_gaps)) if finite_gaps else None,
        "max_contact_face_size": float(contact_size_max),
        "contact_face_size_limit": parameters.contact_cell_size_limit,
        "contact_face_count": len(contact_faces),
        "trigger_counts": trigger_counts,
        "mesh_sha256": mesh_hash(combined),
        "parameters": parameters.to_dict(),
        "generator_features": model.metadata.get("acceptance_features", {}),
    }
