from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from .clearance import (
    _plane_metadata,
    _nearest_on_plane,
    clearance_fn,
    nearest_on_neighbor,
)
from .editing import (
    add_adjacency,
    edit_boundary_controls,
    edit_local_curvature,
    remove_adjacency,
)
from .errors import BusinessError
from .generator import SAMPLE_SEED, write_sample
from .geometry import triangles_intersect
from .loader import load_document, load_model, models_equal_pointwise
from .mesher import boundary_sample_sets, mesh_patch
from .model import DentalModel, MeshParameters
from .pipeline import acceptance_checks, run_model
from .remesh import compare_local_full, remesh_full, remesh_local
from .reporting import _clean, write_json
from .sampling import curvature_subdivision_level


def _canonical(value: Any) -> str:
    return json.dumps(_clean(value), sort_keys=True, separators=(",", ":"), allow_nan=False)


def _load_validation_cases(
    model: DentalModel,
    document: dict[str, Any],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    missing = copy.deepcopy(document)
    missing["patches"][0]["control_points"][0][0][0] = None
    results.append(_expect_error(missing, "E_SURF", "missing control point"))

    mismatch = copy.deepcopy(document)
    mismatch["patches"][1]["control_shape"][0] += 1
    results.append(_expect_error(mismatch, "E_SURF", "control grid shape mismatch"))

    bad_neighbor = copy.deepcopy(document)
    target_patch = next(
        patch for patch in bad_neighbor["patches"] if patch["patch_id"] == "crown_r1c2"
    )
    target_patch["neighbors"]["u_max"] = "missing_neighbor"
    results.append(_expect_error(bad_neighbor, "E_SURF", "missing neighbor identifier"))

    try:
        model.patches["crown_r1c2"].evaluate(1.2, 0.5)
        results.append(
            {
                "case": "parameter outside domain",
                "expected_code": "E_PARA",
                "pass": False,
                "error": "no error raised",
            }
        )
    except BusinessError as exc:
        results.append(
            {
                "case": "parameter outside domain",
                "expected_code": "E_PARA",
                "pass": exc.code == "E_PARA" and exc.field == "u" and exc.allowed == [0.0, 1.0],
                "error": exc.to_dict(),
            }
        )

    crossing_a = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    crossing_b = np.array(
        [[0.2, 0.2, -1.0], [0.2, 0.2, 1.0], [0.8, 0.1, 0.0]]
    )
    adjacent_c = np.array([[1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]])
    detected = triangles_intersect(crossing_a, crossing_b, (0, 1, 2), (3, 4, 5))
    adjacency_excluded = not triangles_intersect(
        crossing_a, adjacent_c, (0, 1, 2), (1, 6, 7)
    )
    results.append(
        {
            "case": "geometric self-intersection detector",
            "pass": bool(detected and adjacency_excluded),
            "crossing_detected": bool(detected),
            "shared_edge_contact_excluded": bool(adjacency_excluded),
        }
    )
    return results


def _expect_error(document: dict[str, Any], code: str, case: str) -> dict[str, Any]:
    try:
        load_document(document)
        return {
            "case": case,
            "expected_code": code,
            "pass": False,
            "error": "no error raised",
        }
    except BusinessError as exc:
        valid_location = (
            exc.patch_id is not None and exc.field is not None
        )
        return {
            "case": case,
            "expected_code": code,
            "pass": bool(exc.code == code and valid_location),
            "error": exc.to_dict(),
        }


def _determinism_record(first, second) -> dict[str, Any]:
    first_violations = {
        "chord": first.analysis.chord_violations,
        "self": first.analysis.self_intersections,
        "regions": first.analysis.clearance_regions,
        "significant_faces": first.analysis.clearance_face_violations,
        "noise_faces": first.analysis.noise_penetration_faces,
        "near_zero": first.analysis.near_zero_faces,
    }
    second_violations = {
        "chord": second.analysis.chord_violations,
        "self": second.analysis.self_intersections,
        "regions": second.analysis.clearance_regions,
        "significant_faces": second.analysis.clearance_face_violations,
        "noise_faces": second.analysis.noise_penetration_faces,
        "near_zero": second.analysis.near_zero_faces,
    }
    checks = {
        "face_count": first.summary["face_count"] == second.summary["face_count"],
        "level_distribution": _canonical(first.summary["level_distribution"])
        == _canonical(second.summary["level_distribution"]),
        "violations": _canonical(first_violations) == _canonical(second_violations),
        "mesh_sha256": first.summary["mesh_sha256"] == second.summary["mesh_sha256"],
        "face_metrics": _canonical(first.analysis.face_records)
        == _canonical(second.analysis.face_records),
        "vertex_metrics": _canonical(first.analysis.vertex_records)
        == _canonical(second.analysis.vertex_records),
    }
    return {
        "pass": all(checks.values()),
        "checks": checks,
        "first_face_count": first.summary["face_count"],
        "second_face_count": second.summary["face_count"],
        "first_mesh_sha256": first.summary["mesh_sha256"],
        "second_mesh_sha256": second.summary["mesh_sha256"],
    }


def _unaffected_unchanged(
    previous: dict[str, Any], local: dict[str, Any], affected: list[str]
) -> dict[str, Any]:
    unchanged = {}
    for patch_id in sorted(previous):
        if patch_id in affected:
            continue
        first = previous[patch_id]
        second = local[patch_id]
        unchanged[patch_id] = bool(
            np.array_equal(first.vertices, second.vertices)
            and np.array_equal(first.faces, second.faces)
            and np.array_equal(first.face_levels, second.face_levels)
            and np.array_equal(first.face_chord_errors, second.face_chord_errors)
        )
    return {"pass": all(unchanged.values()), "patches": unchanged}


def _tolerance_monotonicity(
    model: DentalModel, baseline, parameters: MeshParameters
) -> dict[str, Any]:
    patch_id = "crown_r1c2"
    patch = model.patches[patch_id]
    query = clearance_fn(model)
    loose_parameters = replace(parameters, max_chord_error=0.035)
    loose_boundary = boundary_sample_sets(model, loose_parameters)
    loose_mesh = mesh_patch(
        model, patch, loose_parameters, query, loose_boundary[patch_id]
    )
    tight_faces = baseline.patch_meshes[patch_id].face_count
    loose_faces = loose_mesh.face_count
    curvature_levels = [
        3,
        4,
        5,
        6,
        7,
    ]
    mapped_levels = [
        curvature_subdivision_level(value, 3.0, parameters)
        for value in curvature_levels
    ]
    monotone_levels = all(
        mapped_levels[index] <= mapped_levels[index + 1]
        for index in range(len(mapped_levels) - 1)
    )
    return {
        "pass": bool(loose_faces <= tight_faces and monotone_levels),
        "patch_id": patch_id,
        "loose_tolerance": loose_parameters.max_chord_error,
        "tight_tolerance": parameters.max_chord_error,
        "loose_face_count": loose_faces,
        "tight_face_count": tight_faces,
        "face_count_non_decreasing_when_tolerance_tightens": bool(
            tight_faces >= loose_faces
        ),
        "curvature_levels": mapped_levels,
        "curvature_level_monotone": monotone_levels,
    }


def _truth_gap_check(model: DentalModel) -> dict[str, Any]:
    records = []
    for patch in model.crown_patches:
        neighbor = model.patches.get(patch.contact_neighbor_id or "")
        if neighbor is None:
            continue
        geometry = _plane_metadata(neighbor)
        if not geometry:
            continue
        for contact in patch.contact_points:
            nearest = _nearest_on_plane(np.asarray(contact["xyz"], dtype=float), geometry)
            true_gap = float(contact.get("true_gap", np.nan))
            difference = abs(nearest.signed_distance - true_gap)
            records.append(
                {
                    "patch_id": patch.patch_id,
                    "kind": contact.get("kind"),
                    "true_gap": true_gap,
                    "queried_gap": nearest.signed_distance,
                    "difference": difference,
                }
            )
    return {
        "pass": all(record["difference"] <= 1.0e-9 for record in records),
        "max_difference": max((record["difference"] for record in records), default=0.0),
        "records": records,
    }


def _curvature_truth_check(model: DentalModel) -> dict[str, Any]:
    records = []
    truth = model.metadata.get("curvature_truth", {})
    for sample in truth.get("samples", []):
        patch = model.patches[sample["patch_id"]]
        k1, k2, k_min, k_max, direction_max, direction_min = patch.curvature(
            float(sample["u"]), float(sample["v"])
        )
        records.append(
            {
                "patch_id": patch.patch_id,
                "kind": sample.get("kind"),
                "max_abs_curvature_stored": max(abs(sample["k1"]), abs(sample["k2"])),
                "max_abs_curvature_requeried": max(abs(k1), abs(k2)),
                "k_max_difference": abs(float(sample["k_max"]) - float(k_max)),
                "direction_max_difference": float(
                    np.linalg.norm(
                        np.asarray(sample["direction_max"])
                        - np.asarray(direction_max)
                    )
                ),
                "k_min_difference": abs(float(sample["k_min"]) - float(k_min)),
                "direction_min_difference": float(
                    np.linalg.norm(
                        np.asarray(sample["direction_min"])
                        - np.asarray(direction_min)
                    )
                ),
            }
        )
    return {
        "pass": bool(
            records
            and all(
                record["k_max_difference"] <= 1.0e-12
                and record["k_min_difference"] <= 1.0e-12
                and record["direction_max_difference"] <= 1.0e-10
                and record["direction_min_difference"] <= 1.0e-10
                for record in records
            )
        ),
        "method": truth.get("method"),
        "records": records,
    }


def run_selfcheck(
    output_dir: str | Path = "artifacts/selfcheck",
    sample_path: str | Path = "samples/dental_model_seed_20261203.json",
    seed: int = SAMPLE_SEED,
    parameters: MeshParameters | None = None,
) -> dict[str, Any]:
    parameters = parameters or MeshParameters()
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    sample = Path(sample_path)
    write_sample(sample, seed=seed, scenario="acceptance")
    document = json.loads(sample.read_text(encoding="utf-8"))
    model = load_model(sample)
    model_again = load_model(sample)
    repeated_load = models_equal_pointwise(model, model_again)

    validation = _load_validation_cases(model, document)
    truth_gap = _truth_gap_check(model)
    curvature_truth = _curvature_truth_check(model)

    first = run_model(
        model,
        parameters,
        output_dir=destination,
        write_outputs=True,
        sample_path=sample,
    )
    second_model = load_model(sample)
    second = run_model(second_model, parameters, write_outputs=False)
    determinism = _determinism_record(first, second)
    tolerance = _tolerance_monotonicity(model, first, parameters)

    controls = model.patches["crown_r1c2"].boundaries["u_min"].control_points.copy()
    t = np.linspace(0.0, 1.0, len(controls))
    controls[:, 2] += 0.075 * np.sin(np.pi * t)
    edited = edit_boundary_controls(model, "crown_r1c2", "u_min", controls)
    edited = edit_local_curvature(
        edited,
        "crown_r1c2",
        u=0.025,
        v=0.273,
        radius=0.12,
        amplitude=0.18,
    )
    affected_before_remesh = edited.dependency_set("crown_r1c2")
    local_meshes, affected = remesh_local(
        edited, first.patch_meshes, "crown_r1c2", parameters
    )
    full_meshes = remesh_full(edited, parameters)
    consistency = compare_local_full(local_meshes, full_meshes, affected, parameters)
    unaffected = _unaffected_unchanged(first.patch_meshes, local_meshes, affected)
    edited_acceptance = acceptance_checks(edited, local_meshes, first.analysis, parameters)

    dependency_before = model.dependency_set("crown_r1c2")
    removed = remove_adjacency(model, "crown_r1c2", "u_min")
    dependency_after_remove = removed.dependency_set("crown_r1c2")
    restored = add_adjacency(removed, "crown_r1c2", "u_min", "crown_r1c1")
    dependency_after_add = restored.dependency_set("crown_r1c2")
    adjacency_checks = {
        "pass": (
            dependency_before == sorted(dependency_before)
            and "crown_r1c1" not in dependency_after_remove
            and "crown_r1c1" in dependency_after_add
        ),
        "before": dependency_before,
        "after_remove": dependency_after_remove,
        "after_add": dependency_after_add,
        "cyclic_graph_deterministic_order": dependency_before == sorted(set(dependency_before)),
        "edited_dependency_set": affected_before_remesh,
        "remeshed_patch_ids": affected,
        "neighbor_tooth_not_remeshed": "neighbor_tooth" not in affected,
    }

    checks = {
        "repeated_load_pointwise_equal": repeated_load,
        "load_validation": all(item["pass"] for item in validation),
        "truth_gap": truth_gap["pass"],
        "curvature_truth": curvature_truth["pass"],
        "acceptance": first.acceptance["pass"],
        "determinism": determinism["pass"],
        "tolerance_monotonicity": tolerance["pass"],
        "local_full_consistency": consistency["consistent"],
        "affected_set": bool(
            affected == sorted(affected)
            and affected == sorted(
                [
                    pid
                    for pid in edited.dependency_set("crown_r1c2")
                    if edited.patches[pid].role == "crown"
                ]
            )
        ),
        "unaffected_patches_unchanged": unaffected["pass"],
        "edited_acceptance": edited_acceptance["pass"],
        "adjacency_dependency_updates": adjacency_checks["pass"],
        "self_intersection_geometry_detector": next(
            item["pass"]
            for item in validation
            if item["case"] == "geometric self-intersection detector"
        ),
    }
    selfcheck_report = {
        "pass": all(checks.values()),
        "seed": seed,
        "sample": str(sample),
        "checks": checks,
        "repeated_load_pointwise_equal": repeated_load,
        "validation": validation,
        "truth_gap": truth_gap,
        "curvature_truth": curvature_truth,
        "acceptance": first.acceptance,
        "determinism": determinism,
        "tolerance_monotonicity": tolerance,
        "local_remesh_consistency": consistency,
        "unaffected_patches_unchanged": unaffected,
        "edited_acceptance": edited_acceptance,
        "adjacency_checks": adjacency_checks,
        "output_paths": first.output_paths,
    }
    write_json(destination / "selfcheck_report.json", selfcheck_report)

    report_path = destination / "report.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["local_remesh_consistency"] = consistency
    report["determinism"] = determinism
    report["selfcheck_pass"] = selfcheck_report["pass"]
    report["acceptance"] = first.acceptance
    report["edited_acceptance"] = edited_acceptance
    write_json(report_path, report)
    return selfcheck_report
