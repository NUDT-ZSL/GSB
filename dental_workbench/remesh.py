from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .clearance import clearance_fn
from .mesher import PatchMesh, boundary_sample_sets, mesh_patch, remesh_crown
from .model import DentalModel, MeshParameters, SurfacePatch


def remesh_local(
    model: DentalModel,
    previous: dict[str, PatchMesh],
    edited_patch_id: str,
    parameters: MeshParameters,
) -> tuple[dict[str, PatchMesh], list[str]]:
    """Remesh only the edited patch and its direct neighbours."""
    affected = model.dependency_set(edited_patch_id)
    crown_affected = sorted(
        pid for pid in affected if pid in model.patches and model.patches[pid].role == "crown"
    )
    boundary_sets = boundary_sample_sets(model, parameters)
    query = clearance_fn(model)
    result = dict(previous)
    for patch_id in crown_affected:
        patch = model.patches[patch_id]
        result[patch_id] = mesh_patch(
            model,
            patch,
            parameters,
            query,
            boundary_sets[patch_id],
        )
    return result, crown_affected


def remesh_full(
    model: DentalModel, parameters: MeshParameters
) -> dict[str, PatchMesh]:
    return remesh_crown(model, parameters, clearance_fn(model))


def _shared_edge_parameter_sets(mesh: PatchMesh) -> dict[str, np.ndarray]:
    return {
        edge: sample.params.copy()
        for edge, sample in mesh.boundary_samples.items()
        if sample.shared
    }


def _vertex_category(mesh: PatchMesh, vertex_index: int) -> str:
    u, v = mesh.uvs[vertex_index]
    shared_sets = _shared_edge_parameter_sets(mesh)
    if "u_min" in shared_sets and abs(u) <= 1.0e-9:
        if np.min(np.abs(shared_sets["u_min"] - v)) <= 1.0e-9:
            return "shared_seam"
    if "u_max" in shared_sets and abs(u - 1.0) <= 1.0e-9:
        if np.min(np.abs(shared_sets["u_max"] - v)) <= 1.0e-9:
            return "shared_seam"
    if "v_min" in shared_sets and abs(v) <= 1.0e-9:
        if np.min(np.abs(shared_sets["v_min"] - u)) <= 1.0e-9:
            return "shared_seam"
    if "v_max" in shared_sets and abs(v - 1.0) <= 1.0e-9:
        if np.min(np.abs(shared_sets["v_max"] - u)) <= 1.0e-9:
            return "shared_seam"
    if mesh.vertex_is_boundary[vertex_index]:
        return "outer_boundary"
    return "patch_interior"


def compare_local_full(
    local: dict[str, PatchMesh],
    full: dict[str, PatchMesh],
    affected: list[str],
    parameters: MeshParameters,
) -> dict[str, Any]:
    face_differences: list[dict[str, Any]] = []
    vertex_max_by_category = {
        "shared_seam": 0.0,
        "patch_interior": 0.0,
        "outer_boundary": 0.0,
    }
    per_patch: dict[str, Any] = {}
    for patch_id in sorted(affected):
        local_mesh = local[patch_id]
        full_mesh = full[patch_id]
        vertex_count = min(len(local_mesh.vertices), len(full_mesh.vertices))
        differences = np.linalg.norm(
            local_mesh.vertices[:vertex_count] - full_mesh.vertices[:vertex_count], axis=1
        )
        categories = [_vertex_category(local_mesh, index) for index in range(vertex_count)]
        bad_vertices: set[int] = set()
        for index, (difference, category) in enumerate(zip(differences, categories)):
            vertex_max_by_category[category] = max(vertex_max_by_category[category], float(difference))
            tolerance = (
                parameters.seam_consistency_tolerance
                if category == "shared_seam"
                else parameters.interior_consistency_tolerance
            )
            if difference > tolerance:
                bad_vertices.add(index)
        face_count = min(len(local_mesh.faces), len(full_mesh.faces))
        for face_index in range(face_count):
            face_vertices = local_mesh.faces[face_index]
            issues = []
            if any(int(index) in bad_vertices for index in face_vertices):
                issues.append("vertex_position")
            level_difference = abs(
                int(local_mesh.face_levels[face_index]) - int(full_mesh.face_levels[face_index])
            )
            if level_difference > parameters.level_consistency_tolerance:
                issues.append("subdivision_level")
            chord_difference = abs(
                float(local_mesh.face_chord_errors[face_index])
                - float(full_mesh.face_chord_errors[face_index])
            )
            if chord_difference > parameters.chord_consistency_tolerance:
                issues.append("chord_error")
            if issues:
                face_differences.append(
                    {
                        "patch_id": patch_id,
                        "face_id": face_index,
                        "issues": issues,
                        "vertex_categories": sorted(
                            {categories[int(index)] for index in face_vertices if int(index) < len(categories)}
                        ),
                        "local_level": int(local_mesh.face_levels[face_index]),
                        "full_level": int(full_mesh.face_levels[face_index]),
                        "local_chord_error": float(local_mesh.face_chord_errors[face_index]),
                        "full_chord_error": float(full_mesh.face_chord_errors[face_index]),
                        "position_difference": float(
                            max(
                                [
                                    differences[int(index)]
                                    for index in face_vertices
                                    if int(index) < len(differences)
                                ]
                                or [0.0]
                            )
                        ),
                    }
                )
        if len(local_mesh.vertices) != len(full_mesh.vertices):
            face_differences.append(
                {
                    "patch_id": patch_id,
                    "face_id": None,
                    "issues": ["vertex_count"],
                    "local_vertex_count": len(local_mesh.vertices),
                    "full_vertex_count": len(full_mesh.vertices),
                }
            )
        if len(local_mesh.faces) != len(full_mesh.faces):
            face_differences.append(
                {
                    "patch_id": patch_id,
                    "face_id": None,
                    "issues": ["face_count"],
                    "local_face_count": len(local_mesh.faces),
                    "full_face_count": len(full_mesh.faces),
                }
            )
        per_patch[patch_id] = {
            "vertex_count": len(local_mesh.vertices),
            "face_count": len(local_mesh.faces),
            "max_vertex_position_difference": float(np.max(differences)) if len(differences) else 0.0,
            "max_level_difference": int(
                np.max(np.abs(local_mesh.face_levels[:face_count] - full_mesh.face_levels[:face_count]))
            )
            if face_count
            else 0,
            "max_chord_error_difference": float(
                np.max(
                    np.abs(
                        local_mesh.face_chord_errors[:face_count]
                        - full_mesh.face_chord_errors[:face_count]
                    )
                )
            )
            if face_count
            else 0.0,
            "face_difference_count": sum(
                1 for record in face_differences if record["patch_id"] == patch_id
            ),
        }

    seam_checks: list[dict[str, Any]] = []
    for patch_id in sorted(affected):
        local_mesh = local[patch_id]
        full_mesh = full[patch_id]
        for edge in ("u_min", "u_max", "v_min", "v_max"):
            local_set = local_mesh.boundary_samples.get(edge)
            full_set = full_mesh.boundary_samples.get(edge)
            if local_set is None or full_set is None or not local_set.shared:
                continue
            count_match = len(local_set.params) == len(full_set.params)
            max_difference = (
                float(np.max(np.linalg.norm(local_set.xyz - full_set.xyz, axis=1)))
                if count_match and len(local_set.xyz)
                else float("inf")
            )
            seam_checks.append(
                {
                    "patch_id": patch_id,
                    "edge": edge,
                    "sample_count": len(local_set.params),
                    "max_sample_position_difference": max_difference,
                    "consistent": bool(
                        count_match and max_difference <= parameters.seam_consistency_tolerance
                    ),
                }
            )
    consistent = not face_differences and all(item["consistent"] for item in seam_checks)
    return {
        "consistent": bool(consistent),
        "conclusion": "局部重镶嵌与全量重镶嵌一致" if consistent else "发现局部/全量差异",
        "affected_patch_ids": sorted(affected),
        "thresholds": {
            "shared_seam_position": parameters.seam_consistency_tolerance,
            "patch_interior_position": parameters.interior_consistency_tolerance,
            "subdivision_level": parameters.level_consistency_tolerance,
            "chord_error": parameters.chord_consistency_tolerance,
        },
        "max_vertex_position_difference_by_category": vertex_max_by_category,
        "per_patch": per_patch,
        "seam_checks": seam_checks,
        "face_differences": face_differences,
    }
