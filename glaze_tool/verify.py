"""Acceptance checks against embedded pigment and shape truth."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .condition import build_condition
from .dependency import build_dependency_weights, effective_vertex_conditions
from .generation import generate_surface
from .io_utils import load_json
from .shape import load_mesh
from .validation import build_violation_report


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _find_truth_key(truth_map: dict[str, Any], mesh_path: str) -> str | None:
    mesh_name = Path(mesh_path).name
    for key in truth_map.keys():
        if Path(key).name == mesh_name:
            return key
    return None


def verify_run(run_dir: str | Path, truth_paths: dict[str, str] | None = None) -> dict[str, Any]:
    run_dir = Path(run_dir)
    manifest = load_json(run_dir / "run_manifest.json")
    truth_paths = truth_paths or manifest.get("truth", {})
    condition = load_json(run_dir / manifest["files"]["condition"])
    colors_payload = load_json(run_dir / manifest["files"]["colors"])
    shape_stored = load_json(run_dir / manifest["files"]["shape_constraints"])
    violations_stored = load_json(run_dir / manifest["files"]["violations"])

    formula_path = manifest["inputs"]["formula"]
    curve_path = manifest["inputs"]["curve"]
    mesh_path = manifest["inputs"]["mesh"]
    params_path = manifest["inputs"]["params"]
    rebuilt_condition = build_condition(formula_path, curve_path)
    mesh = load_mesh(mesh_path)
    params_payload = load_json(params_path)
    repeated = generate_surface(
        rebuilt_condition,
        mesh,
        params_payload,
        manifest["seed"],
        manifest["steps"],
    )
    repeated_violations = build_violation_report(
        mesh, repeated["colors"], repeated["shape_field"], params_payload
    )
    rebuilt_condition["decoded_palette_interval"] = repeated["palette_interval"]
    rebuilt_condition["palette_interval"] = repeated["palette_interval"]

    stored_colors = np.asarray(colors_payload["rgb"], dtype=np.int64)
    color_rerun_equal = bool(
        stored_colors.shape == repeated["colors"].shape
        and np.array_equal(stored_colors, repeated["colors"])
    )
    color_mismatch_vertices = (
        np.flatnonzero(np.any(stored_colors != repeated["colors"], axis=1)).tolist()
        if stored_colors.shape == repeated["colors"].shape
        else list(range(mesh.vertex_count))
    )
    violations_rerun_equal = _canonical(violations_stored) == _canonical(repeated_violations)
    condition_rerun_equal = _canonical(condition) == _canonical(rebuilt_condition)
    shape_rerun_equal = _canonical(shape_stored) == _canonical(repeated["shape_field"])

    weights = build_dependency_weights(rebuilt_condition, mesh)
    local_conditions = effective_vertex_conditions(rebuilt_condition, mesh, weights)
    out_of_palette: list[int] = []
    for vertex in range(mesh.vertex_count):
        low_i = np.ceil(local_conditions["palette_low"][vertex] * 255.0 - 1e-10)
        high_i = np.floor(local_conditions["palette_high"][vertex] * 255.0 + 1e-10)
        color = stored_colors[vertex]
        if np.any(color < low_i) or np.any(color > high_i):
            out_of_palette.append(vertex)

    formula_truth_check: dict[str, Any] = {
        "checked": False,
        "colors_within_embedded_palette": len(out_of_palette) == 0,
        "out_of_palette_vertices": out_of_palette,
    }
    if truth_paths.get("formula_truth"):
        formula_truth = load_json(truth_paths["formula_truth"])
        candidate_id = manifest.get("candidate_id")
        candidate_truth = formula_truth.get("candidates", {}).get(candidate_id)
        if candidate_truth is None:
            formula_truth_check.update({"checked": False, "reason": "candidate not in formula truth"})
        else:
            expected_low = np.asarray(candidate_truth["interval_rgb01"][0], dtype=np.float64)
            expected_high = np.asarray(candidate_truth["interval_rgb01"][1], dtype=np.float64)
            stored_low = np.asarray(rebuilt_condition["base_palette_interval"][0], dtype=np.float64)
            stored_high = np.asarray(rebuilt_condition["base_palette_interval"][1], dtype=np.float64)
            formula_truth_check.update(
                {
                    "checked": True,
                    "base_palette_matches_truth": bool(
                        np.allclose(expected_low, stored_low, atol=1e-12)
                        and np.allclose(expected_high, stored_high, atol=1e-12)
                    ),
                    "expected_center_rgb01": candidate_truth["center_rgb01"],
                    "expected_interval_rgb01": candidate_truth["interval_rgb01"],
                    "mapping": candidate_truth["mapping"],
                }
            )

    shape_truth_check: dict[str, Any] = {
        "checked": False,
        "must_violate_present": None,
        "must_pass_clean": None,
        "missing_violations": [],
        "unexpected_must_pass_violations": [],
    }
    if truth_paths.get("shape_truth"):
        shape_truth = load_json(truth_paths["shape_truth"])
        key = _find_truth_key(shape_truth.get("meshes", {}), mesh_path)
        if key is None:
            shape_truth_check.update({"reason": "mesh not present in shape truth"})
        else:
            entry = shape_truth["meshes"][key]
            flagged = set(repeated["shape_field"]["summary"]["violating_vertex_indices"])
            missing = sorted(set(entry.get("must_violate", [])) - flagged)
            unexpected = sorted(set(entry.get("must_pass", [])) & flagged)
            shape_truth_check.update(
                {
                    "checked": True,
                    "truth_key": key,
                    "must_violate": entry.get("must_violate", []),
                    "must_pass": entry.get("must_pass", []),
                    "flagged_vertices": sorted(flagged),
                    "missing_violations": missing,
                    "unexpected_must_pass_violations": unexpected,
                    "must_violate_present": len(missing) == 0,
                    "must_pass_clean": len(unexpected) == 0,
                }
            )

    checks = {
        "condition_recomputed_exactly": condition_rerun_equal,
        "colors_repeated_bitwise_equal": color_rerun_equal,
        "shape_constraints_repeated_exactly": shape_rerun_equal,
        "violations_repeated_exactly": violations_rerun_equal,
        "all_colors_inside_embedded_palette": len(out_of_palette) == 0,
        "formula_truth_checked": formula_truth_check,
        "shape_truth_checked": shape_truth_check,
    }
    ok = (
        condition_rerun_equal
        and color_rerun_equal
        and shape_rerun_equal
        and violations_rerun_equal
        and len(out_of_palette) == 0
        and (
            not formula_truth_check["checked"]
            or bool(formula_truth_check.get("base_palette_matches_truth"))
        )
        and (
            not shape_truth_check["checked"]
            or (
                bool(shape_truth_check.get("must_violate_present"))
                and bool(shape_truth_check.get("must_pass_clean"))
            )
        )
    )
    return {
        "schema": "glaze-verification/v1",
        "ok": bool(ok),
        "run_dir": str(run_dir),
        "seed": manifest["seed"],
        "steps": manifest["steps"],
        "candidate_id": manifest.get("candidate_id"),
        "checks": checks,
        "color_mismatch_vertices": color_mismatch_vertices,
        "violation_counts": repeated_violations["summary"],
    }

