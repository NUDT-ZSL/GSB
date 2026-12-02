from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .analysis import MeshAnalysis, analyze_mesh, summary_statistics
from .clearance import clearance_fn, nearest_on_neighbor
from .generator import model_to_document, write_sample
from .loader import load_model
from .mesher import PatchMesh, boundary_sample_sets, remesh_crown
from .model import DentalModel, MeshParameters
from .reporting import (
    write_diagnostic_plots,
    write_face_metrics_csv,
    write_json,
    write_obj,
    write_vertex_metrics_csv,
)


@dataclass
class RunResult:
    model: DentalModel
    patch_meshes: dict[str, PatchMesh]
    analysis: MeshAnalysis
    summary: dict[str, Any]
    acceptance: dict[str, Any]
    output_paths: dict[str, str]


def _incident_faces(mesh: PatchMesh) -> dict[int, list[int]]:
    incident: dict[int, list[int]] = {}
    for face_index, triangle in enumerate(mesh.faces):
        for vertex in triangle:
            incident.setdefault(int(vertex), []).append(face_index)
    return incident


def _seam_checks(model: DentalModel, parameters: MeshParameters) -> dict[str, Any]:
    sample_sets = boundary_sample_sets(model, parameters)
    seams: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for patch_id, edges in sample_sets.items():
        for edge, sample in edges.items():
            if sample.shared and sample.seam_key is not None:
                seams.setdefault(sample.seam_key, []).append(
                    {
                        "patch_id": patch_id,
                        "edge": edge,
                        "params": sample.params,
                        "xyz": sample.xyz,
                    }
                )
    records = []
    all_equal = True
    for seam_key, sides in sorted(seams.items()):
        if len(sides) != 2:
            all_equal = False
            records.append({"seam": list(seam_key), "consistent": False, "reason": "not two sides"})
            continue
        first, second = sides
        count_equal = len(first["xyz"]) == len(second["xyz"])
        max_difference = (
            float(np.max(np.linalg.norm(first["xyz"] - second["xyz"], axis=1)))
            if count_equal and len(first["xyz"])
            else float("inf")
        )
        consistent = bool(
            count_equal and max_difference <= parameters.seam_consistency_tolerance
        )
        all_equal = all_equal and consistent
        records.append(
            {
                "seam": [list(first["patch_id"] + ":" + first["edge"]), list(second["patch_id"] + ":" + second["edge"])],
                "sample_count_first": len(first["xyz"]),
                "sample_count_second": len(second["xyz"]),
                "max_position_difference": max_difference,
                "consistent": consistent,
            }
        )
    return {"consistent": bool(all_equal), "seams": records}


def acceptance_checks(
    model: DentalModel,
    patch_meshes: dict[str, PatchMesh],
    analysis: MeshAnalysis,
    parameters: MeshParameters,
) -> dict[str, Any]:
    query = clearance_fn(model)
    contact_gap_samples: list[dict[str, Any]] = []
    zero_negative_vertex_count = 0
    uncovered_zero_negative_vertices = 0
    contact_face_size_max = 0.0
    cusp_checks: list[dict[str, Any]] = []

    for patch in sorted(model.crown_patches, key=lambda item: item.patch_id):
        mesh = patch_meshes[patch.patch_id]
        incident = _incident_faces(mesh)
        gaps = np.asarray(
            [
                query(patch, point) if patch.contact_neighbor_id is not None else np.inf
                for point in mesh.vertices
            ]
        )
        if patch.contact_neighbor_id is not None:
            for vertex_index, gap in enumerate(gaps):
                if gap <= 0.0:
                    zero_negative_vertex_count += 1
                    faces = incident.get(vertex_index, [])
                    if not faces or not any(
                        "gap" in mesh.face_triggers[face_index] for face_index in faces
                    ):
                        uncovered_zero_negative_vertices += 1
            for face_index, triggers in enumerate(mesh.face_triggers):
                if "gap" not in triggers:
                    continue
                triangle = mesh.faces[face_index]
                points = mesh.vertices[triangle]
                size = max(
                    float(np.linalg.norm(points[1] - points[0])),
                    float(np.linalg.norm(points[2] - points[1])),
                    float(np.linalg.norm(points[0] - points[2])),
                )
                contact_face_size_max = max(contact_face_size_max, size)
        for contact in patch.contact_points:
            point = np.asarray(contact["xyz"], dtype=float)
            nearest_vertex = int(np.argmin(np.linalg.norm(mesh.vertices - point, axis=1)))
            nearest = nearest_on_neighbor(model, patch, point)
            contact_gap_samples.append(
                {
                    "patch_id": patch.patch_id,
                    "kind": contact.get("kind", "contact"),
                    "parameter": [contact["u"], contact["v"]],
                    "true_gap": float(contact.get("true_gap", np.nan)),
                    "nearest_vertex_index": nearest_vertex,
                    "nearest_vertex_gap": (
                        float(nearest.signed_distance) if nearest is not None else None
                    ),
                    "nearest_vertex_distance": float(
                        np.linalg.norm(mesh.vertices[nearest_vertex] - point)
                    ),
                }
            )
        for cusp in patch.metadata.get("high_curvature_points", []):
            u, v = float(cusp["u"]), float(cusp["v"])
            point = patch.evaluate(u, v)
            nearest_vertex = int(np.argmin(np.linalg.norm(mesh.vertices - point, axis=1)))
            faces = incident.get(nearest_vertex, [])
            cusp_checks.append(
                {
                    "patch_id": patch.patch_id,
                    "kind": cusp.get("kind"),
                    "u": u,
                    "v": v,
                    "curvature": float(abs(patch.curvature(u, v)[3])),
                    "nearest_vertex_index": nearest_vertex,
                    "incident_face_count": len(faces),
                    "incident_max_level": int(max((mesh.face_levels[i] for i in faces), default=0)),
                    "incident_triggers": sorted(
                        {trigger for i in faces for trigger in mesh.face_triggers[i]}
                    ),
                    "curvature_refined": bool(
                        any(
                            "curvature" in mesh.face_triggers[i] and mesh.face_levels[i] > parameters.min_level
                            for i in faces
                        )
                    ),
                }
            )

    seam_checks = _seam_checks(model, parameters)
    zero_samples = [
        sample for sample in contact_gap_samples if sample["kind"] == "zero_contact"
    ]
    checks = {
        "large_curvature_cusp_detected": bool(
            any(item["curvature"] >= 4.0 and item["curvature_refined"] for item in cusp_checks)
        ),
        "contact_faces_refined": bool(contact_face_size_max > 0.0),
        "contact_face_size_within_limit": bool(
            contact_face_size_max <= parameters.contact_cell_size_limit
        ),
        "zero_negative_vertices_not_missed": uncovered_zero_negative_vertices == 0,
        "zero_gap_sample_present": len(zero_samples) >= 1,
        "no_significant_geometry_violations": bool(
            not analysis.chord_violations and not analysis.self_intersections
        ),
        "shared_boundaries_identical": bool(seam_checks["consistent"]),
    }
    return {
        "pass": all(checks.values()),
        "checks": checks,
        "zero_negative_vertex_count": zero_negative_vertex_count,
        "uncovered_zero_negative_vertices": uncovered_zero_negative_vertices,
        "contact_face_size_max": contact_face_size_max,
        "contact_face_size_limit": parameters.contact_cell_size_limit,
        "contact_gap_samples": contact_gap_samples,
        "cusp_checks": cusp_checks,
        "seam_checks": seam_checks,
    }


def run_model(
    model: DentalModel,
    parameters: MeshParameters,
    *,
    output_dir: str | Path | None = None,
    write_outputs: bool = True,
    sample_path: str | Path | None = None,
) -> RunResult:
    parameters.validate()
    patch_meshes = remesh_crown(model, parameters, clearance_fn(model))
    analysis = analyze_mesh(model, patch_meshes, parameters)
    summary = summary_statistics(model, analysis, parameters)
    acceptance = acceptance_checks(model, patch_meshes, analysis, parameters)
    paths: dict[str, str] = {}
    if output_dir is not None and write_outputs:
        destination = Path(output_dir)
        destination.mkdir(parents=True, exist_ok=True)
        plot_paths = write_diagnostic_plots(destination, model, analysis, parameters)
        paths.update(plot_paths)
        paths["report"] = str(
            write_json(
                destination / "report.json",
                {
                    "summary": summary,
                    "acceptance": acceptance,
                    "local_remesh_consistency": None,
                    "determinism": None,
                },
            )
        )
        paths["violations"] = str(
            write_json(
                destination / "violations.json",
                {
                    "chord_error_violations": analysis.chord_violations,
                    "self_intersection_violations": analysis.self_intersections,
                    "significant_penetration_regions": analysis.clearance_regions,
                    "significant_penetration_faces": analysis.clearance_face_violations,
                    "numeric_noise_penetration_faces": analysis.noise_penetration_faces,
                    "near_zero_faces": analysis.near_zero_faces,
                },
            )
        )
        paths["face_metrics"] = str(
            write_face_metrics_csv(destination / "face_metrics.csv", analysis)
        )
        paths["vertex_metrics"] = str(
            write_vertex_metrics_csv(destination / "vertex_metrics.csv", analysis)
        )
        paths["mesh"] = str(write_obj(destination / "crown_mesh.obj", analysis.combined))
        diagnostic_values = {
            "seed": model.seed,
            "face_count": len(analysis.face_records),
            "curvature": {
                "column": "max_curvature",
                "min": float(min(record["max_curvature"] for record in analysis.face_records)),
                "max": float(max(record["max_curvature"] for record in analysis.face_records)),
                "colourmap": "turbo",
            },
            "subdivision_level": {
                "column": "level",
                "levels": sorted({record["level"] for record in analysis.face_records}),
                "colourmap": "viridis_discrete",
            },
            "clearance": {
                "column": "min_gap",
                "noise_tolerance": parameters.numeric_noise_tolerance,
                "categories": {
                    "not_applicable": 0,
                    "clear_positive": 1,
                    "near_zero": 2,
                    "numeric_noise_penetration": 3,
                    "significant_penetration": 4,
                },
            },
            "source_csv": paths["face_metrics"],
        }
        paths["diagnostic_values"] = str(
            write_json(destination / "diagnostic_values.json", diagnostic_values)
        )
        paths["sample"] = str(
            write_json(destination / "sample_manifest.json", model_to_document(model))
        )
        if sample_path is not None:
            paths["sample_source"] = str(sample_path)
    return RunResult(
        model=model,
        patch_meshes=patch_meshes,
        analysis=analysis,
        summary=summary,
        acceptance=acceptance,
        output_paths=paths,
    )


def prepare_sample(path: str | Path, seed: int) -> DentalModel:
    write_sample(path, seed=seed, scenario="acceptance")
    return load_model(path)
