"""End-to-end solve for one scene configuration and artifact output."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .config import SolveConfig
from .geometry import (
    Patch,
    corridor_boxes,
    form_factor_matrix,
    patch_arrays,
    reciprocity_errors,
    row_sum_diagnostics,
    segments_inside_union,
    view_factor_patch_pair,
)
from .radiosity import solve_radiosity
from .report import write_csv, write_diagnostic_report, write_json, write_npy
from .schema import validate_scene
from .snapshot import build_snapshot, write_snapshot
from .smoke_field import SmokeField
from .synthesis import (
    build_view_couplings,
    composite_all_viewpoints,
    order_independence_permutation_check,
    synthesize_patch_illuminance,
    view_transmittance_matrix,
)
from .transport import (
    build_pair_paths,
    build_view_paths,
    compute_transmittance,
    transmittance_matrix,
)
from .visibility import build_recommendations, classify_segments
from .responses import compute_source_responses


@dataclass
class PipelineResult:
    scene: Any
    config: SolveConfig
    validation: dict[str, Any]
    patch_arrays: dict[str, np.ndarray]
    f_matrix: np.ndarray
    ff_report: dict[str, Any]
    rad: Any
    pair_table: Any
    view_table: Any
    trans_report_pair: dict[str, Any]
    trans_report_view: dict[str, Any]
    t_matrix: np.ndarray
    t_view: np.ndarray
    synth: dict[str, np.ndarray]
    wv: np.ndarray
    e_base_view: np.ndarray
    e_smoke_view: np.ndarray
    view_details: list[dict[str, Any]]
    order_check: dict[str, Any]
    segments: list[dict[str, Any]]
    recommendations: list[dict[str, Any]]
    responses: dict[str, Any]
    reference_check: dict[str, Any]
    monotonic: dict[str, Any]
    timings: dict[str, float] = field(default_factory=dict)


def evaluate_form_factor_checks(scene: Any, f_matrix: np.ndarray,
                                config: SolveConfig) -> list[dict[str, Any]]:
    index_by_id = {p.patch_id: i for i, p in enumerate(scene.patches)}
    results = []
    for check in scene.form_factor_checks:
        f_analytic = float(check["f_analytic"])
        if check.get("kind") == "canonical":
            source = Patch.from_dict(check["source_patch"])
            target = Patch.from_dict(check["target_patch"])
            f_numeric = view_factor_patch_pair(
                source, target, order=config.form_analytic_order)
            tol = config.ff_canonical_tol
            matrix_value = None
        else:
            i = index_by_id[check["source_patch_id"]]
            j = index_by_id[check["target_patch_id"]]
            matrix_value = float(f_matrix[i, j])
            source = scene.patches[i]
            target = scene.patches[j]
            f_numeric = view_factor_patch_pair(
                source, target, order=config.form_analytic_order)
            tol = config.ff_analytic_tol
        abs_diff = abs(f_numeric - f_analytic)
        rel_diff = abs_diff / max(abs(f_analytic), 1e-300)
        passed = abs_diff <= max(tol, tol * max(abs(f_analytic), 1.0))
        results.append({
            "check_id": check["check_id"],
            "family": check["family"],
            "kind": check.get("kind", "in_scene"),
            "params": check["params"],
            "f_analytic": f_analytic,
            "f_numeric_high_order": float(f_numeric),
            "f_matrix_entry": matrix_value,
            "abs_diff": abs_diff,
            "rel_diff": rel_diff,
            "tolerance": tol,
            "passed": bool(passed),
        })
    return results


def evaluate_reference_irradiance(scene: Any,
                                  config: SolveConfig) -> dict[str, Any]:
    from .geometry import diff_view_point_to_patch

    patch_by_id = scene.patch_by_id()
    results = []
    for ref in scene.reference_points:
        numeric = 0.0
        per_light = []
        for light in scene.lights:
            fixture = patch_by_id[str(light["fixture_patch_id"])]
            f_d = diff_view_point_to_patch(
                ref["position"], ref["sensor_normal"], fixture,
                order=config.viewpoint_quad_order + 8)
            direct = f_d * fixture.emission
            numeric += direct
            per_light.append({"light_id": light["light_id"], "numeric_direct_lux": float(direct)})
        analytic = float(ref["analytic_direct_lux"])
        abs_diff = abs(numeric - analytic)
        rel_diff = abs_diff / max(analytic, 1e-12)
        results.append({
            "ref_id": ref["ref_id"],
            "s": ref["s"],
            "analytic_direct_lux": analytic,
            "numeric_direct_lux": float(numeric),
            "per_light": per_light,
            "abs_diff": float(abs_diff),
            "rel_diff": float(rel_diff),
            "passed": bool(rel_diff <= config.ref_irradiance_rel_tol
                          or abs_diff <= 1e-6),
        })
    passed = sum(1 for r in results if r["passed"])
    return {
        "results": results,
        "passed": passed,
        "total": len(results),
        "max_rel_diff": float(max((r["rel_diff"] for r in results), default=0.0)),
        "tolerance": config.ref_irradiance_rel_tol,
    }


def solve_scene(scene: Any, config: SolveConfig | None = None) -> PipelineResult:
    config = config or SolveConfig()
    timings: dict[str, float] = {}
    t0 = time.perf_counter()
    validation = validate_scene(scene)
    timings["validate"] = time.perf_counter() - t0

    arrays = patch_arrays(scene.patches)

    boxes = corridor_boxes(scene.spec.lx, scene.spec.ly,
                            scene.spec.half_width, scene.spec.height)

    t0 = time.perf_counter()
    f_matrix, corrected_pairs = form_factor_matrix(
        scene.patches, order=config.form_quad_order, occlusion_boxes=boxes)
    timings["form_factors"] = time.perf_counter() - t0

    row_sum = row_sum_diagnostics(f_matrix)
    reciprocity = reciprocity_errors(f_matrix, arrays["areas"])
    analytic = evaluate_form_factor_checks(scene, f_matrix, config)
    active = int(np.sum(f_matrix > 1e-6))
    blocked = len(corrected_pairs)
    pairs = np.argwhere(f_matrix > 1e-6)
    if pairs.size:
        a_pts = arrays["centers"][pairs[:, 0]]
        b_pts = arrays["centers"][pairs[:, 1]]
        visible = segments_inside_union(a_pts, b_pts, boxes)
        blocked = int(np.sum(~visible))
    ff_report = {
        "n_patches": len(scene.patches),
        "quad_order": config.form_quad_order,
        "row_sum": row_sum,
        "reciprocity": reciprocity,
        "analytic": analytic,
        "analytic_passed": sum(1 for c in analytic if c["passed"]),
        "analytic_total": len(analytic),
        "active_pairs": active,
        "center_occluded_pairs": blocked,
        "occlusion_corrected_pairs": len(corrected_pairs),
    }

    t0 = time.perf_counter()
    rad = solve_radiosity(f_matrix, arrays["rho"], arrays["emission"], config,
                          areas=arrays["areas"])
    timings["radiosity"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    pair_table = build_pair_paths(arrays, f_matrix)
    trans_report_pair = compute_transmittance(pair_table, scene.field, config)
    view_table = build_view_paths(arrays, scene.viewpoints)
    trans_report_view = compute_transmittance(view_table, scene.field, config)
    timings["transmittance"] = time.perf_counter() - t0

    t_matrix = transmittance_matrix(len(scene.patches), pair_table)
    t_view = view_transmittance_matrix(view_table, len(scene.viewpoints),
                                        len(scene.patches))

    synth = synthesize_patch_illuminance(
        f_matrix, t_matrix, rad.B, rad.H, arrays["emission"], arrays["rho"])

    wv = build_view_couplings(scene.patches, scene.viewpoints,
                              order=config.viewpoint_quad_order)
    e_base_view = wv @ rad.B
    e_smoke_view, view_details = composite_all_viewpoints(
        arrays, scene.viewpoints, synth["B_smoke"], t_view, wv, config)
    order_check = order_independence_permutation_check(
        arrays, scene.viewpoints, synth["B_smoke"], t_view, wv, config)

    segments = classify_segments(scene.viewpoints, e_smoke_view, e_base_view,
                                 config.visibility_threshold_lux)
    responses = compute_source_responses(
        f_matrix, t_matrix, wv, t_view, arrays, scene.patches,
        scene.lights, config)
    recommendations = build_recommendations(
        segments, scene.viewpoints, scene.lights, responses["ViewResp"],
        e_smoke_view, e_base_view, config)

    reference_check = evaluate_reference_irradiance(scene, config)

    patch_viol = int(np.sum(synth["H_smoke"] > rad.H * (1.0 + 1e-12) + 1e-12))
    view_viol = int(np.sum(e_smoke_view > e_base_view * (1.0 + 1e-12) + 1e-12))
    monotonic = {
        "patch_violations": patch_viol,
        "view_violations": view_viol,
        "patch_min_ratio": float(synth["ratio_smoke_over_base"].min()),
        "patch_max_ratio": float(synth["ratio_smoke_over_base"].max()),
        "view_min_ratio": float(np.min(e_smoke_view / np.maximum(e_base_view, 1e-300))),
        "view_max_ratio": float(np.max(e_smoke_view / np.maximum(e_base_view, 1e-300))),
    }

    return PipelineResult(
        scene=scene, config=config, validation=validation, patch_arrays=arrays,
        f_matrix=f_matrix, ff_report=ff_report, rad=rad, pair_table=pair_table,
        view_table=view_table, trans_report_pair=trans_report_pair,
        trans_report_view=trans_report_view, t_matrix=t_matrix, t_view=t_view,
        synth=synth, wv=wv, e_base_view=e_base_view, e_smoke_view=e_smoke_view,
        view_details=view_details, order_check=order_check, segments=segments,
        recommendations=recommendations, responses=responses,
        reference_check=reference_check, monotonic=monotonic, timings=timings)


# ---------------------------------------------------------------------------
# Artifact output
# ---------------------------------------------------------------------------

def patch_rows(result: PipelineResult) -> list[dict[str, Any]]:
    arrays = result.patch_arrays
    rows = []
    for i, patch in enumerate(result.scene.patches):
        rows.append({
            "patch_id": patch.patch_id,
            "role": patch.role,
            "zone": patch.zone,
            "area_m2": patch.area,
            "center_x": patch.center[0], "center_y": patch.center[1],
            "center_z": patch.center[2],
            "normal_x": patch.normal[0], "normal_y": patch.normal[1],
            "normal_z": patch.normal[2],
            "reflectance": patch.reflectance,
            "emission_exitance_lm_m2": patch.emission,
            "H0_smoke_free_lux": float(result.rad.H[i]),
            "B0_radiosity_lm_m2": float(result.rad.B[i]),
            "H_smoke_lux": float(result.synth["H_smoke"][i]),
            "H_direct_smoke_lux": float(result.synth["H_direct_smoke"][i]),
            "H_indirect_smoke_lux": float(result.synth["H_indirect_smoke"][i]),
            "B_smoke_exitance_lm_m2": float(result.synth["B_smoke"][i]),
            "attenuation_ratio": float(result.synth["ratio_smoke_over_base"][i]),
            "light_id": patch.light_id or "",
        })
    return rows


def viewpoint_rows(result: PipelineResult) -> list[dict[str, Any]]:
    rows = []
    for d in result.view_details:
        v = result.scene.viewpoints[d["view_index"]]
        rows.append({
            "vp_id": d["vp_id"],
            "s_m": d["s"],
            "x": v["position"][0], "y": v["position"][1], "z": v["position"][2],
            "E_base_smoke_free_lux": float(result.e_base_view[d["view_index"]]),
            "E_smoke_lux": d["illuminance_lux"],
            "E_fsum_lux": d["illuminance_fsum_lux"],
            "effective_ratio": float(d["illuminance_lux"] /
                                     max(result.e_base_view[d["view_index"]], 1e-300)),
            "order_indep_shuffled_diff": d["order_indep_shuffled_diff"],
            "contributing_patches": d["contributing_patches"],
        })
    return rows


def write_run_artifacts(result: PipelineResult, out_dir: str | Path,
                        *, write_snapshot_file: bool = True) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    paths["patch_list_json"] = write_json(out / "patch_list.json", result.validation)
    paths["patches_csv"] = write_csv(out / "patches.csv", patch_rows(result))
    paths["lights_json"] = write_json(out / "lights.json", result.scene.lights)
    paths["form_factors_npy"] = write_npy(out / "form_factors.npy", result.f_matrix)
    paths["form_factor_report_json"] = write_json(out / "form_factor_report.json", result.ff_report)

    rad_report = result.rad.to_report()
    rad_report["config_tolerance"] = result.config.radiosity_tol
    rad_report["max_iter"] = result.config.radiosity_max_iter
    paths["radiosity_trace_json"] = write_json(out / "radiosity_trace.json", rad_report)
    paths["base_illuminance_csv"] = write_csv(out / "base_illuminance.csv", [
        {"patch_id": row["patch_id"], "role": row["role"], "zone": row["zone"],
         "area_m2": row["area_m2"], "reflectance": row["reflectance"],
         "emission_exitance": row["emission_exitance_lm_m2"],
         "H0_lux": row["H0_smoke_free_lux"], "B0_lm_m2": row["B0_radiosity_lm_m2"]}
        for row in patch_rows(result)])

    paths["trans_pair_csv"] = write_csv(
        out / "transmittance_pair_paths.csv", result.pair_table.row_dicts())
    paths["trans_view_csv"] = write_csv(
        out / "transmittance_view_paths.csv", result.view_table.row_dicts())
    paths["trans_report_json"] = write_json(out / "transmittance_report.json", {
        "pair_paths": result.trans_report_pair,
        "view_paths": result.trans_report_view,
    })

    paths["smoke_patch_csv"] = write_csv(out / "smoke_patch_illuminance.csv",
                                          patch_rows(result))
    paths["viewpoint_csv"] = write_csv(out / "viewpoint_illuminance.csv",
                                        viewpoint_rows(result))
    paths["viewpoint_composite_json"] = write_json(
        out / "viewpoint_composite.json",
        {"ordering": "far-to-near depth sorted transparent composite",
         "viewpoints": result.view_details})
    paths["segments_csv"] = write_csv(out / "visibility_segments.csv", result.segments)
    paths["segments_json"] = write_json(out / "visibility_segments.json", result.segments)
    paths["recommendations_json"] = write_json(out / "recommendations.json",
                                                result.recommendations)
    paths["reference_check_json"] = write_json(out / "reference_irradiance_check.json",
                                                 result.reference_check)
    paths["monotonic_json"] = write_json(out / "monotonic_check.json", result.monotonic)
    paths["order_check_json"] = write_json(out / "viewpoint_order_check.json",
                                            result.order_check)

    summary = {
        "patch_count": len(result.scene.patches),
        "viewpoint_count": len(result.scene.viewpoints),
        "radiosity_iterations": result.rad.iterations,
        "radiosity_converged": result.rad.converged,
        "radiosity_final_residual": result.rad.final_update_residual,
        "invisible_segment_count": sum(1 for s in result.segments if s["status"] == "invisible"),
        "invisible_segments": [s["segment_id"] for s in result.segments
                                if s["status"] == "invisible"],
        "H0_min": float(result.rad.H.min()), "H0_max": float(result.rad.H.max()),
        "H_smoke_min": float(result.synth["H_smoke"].min()),
        "H_smoke_max": float(result.synth["H_smoke"].max()),
        "E_view_smoke": [float(x) for x in result.e_smoke_view],
        "E_view_base": [float(x) for x in result.e_base_view],
        "ff_analytic_passed": result.ff_report["analytic_passed"],
        "ff_analytic_total": result.ff_report["analytic_total"],
        "trans_pair_max_ref_diff": result.trans_report_pair["max_abs_quad_vs_exact_ref"],
        "reference_max_rel_diff": result.reference_check["max_rel_diff"],
        "monotonic": result.monotonic,
        "timings_seconds": result.timings,
        "config_hash": result.config.config_hash(),
    }
    paths["run_manifest_json"] = write_json(out / "run_manifest.json", {
        "schema": "smoke-egress-run-manifest/v1",
        "version": "1.0.0",
        "versions": result.scene.versions,
        "config": result.config.to_dict(),
        "summary": summary,
    })

    report_path = write_diagnostic_report(result, out)
    paths["diagnostic_report_md"] = report_path

    if write_snapshot_file:
        snapshot = build_snapshot(
            scene_versions=result.scene.versions, seed=result.scene.seed,
            config=result.config.to_dict(), summary=summary,
            patch_rows=patch_rows(result), viewpoint_rows=viewpoint_rows(result),
            segments=result.segments, recommendations=result.recommendations,
            transmittance_summary={
                "pair": {k: v for k, v in result.trans_report_pair.items()
                          if k not in ("sensitivity_by_count",)},
                "view": {k: v for k, v in result.trans_report_view.items()
                          if k not in ("sensitivity_by_count",)},
            })
        paths["snapshot_json"] = write_snapshot(out, snapshot)
    return paths


def run_pipeline(scene_dir: str | Path, out_dir: str | Path,
                 config: SolveConfig | None = None) -> PipelineResult:
    from .schema import load_scene

    scene = load_scene(scene_dir, validate=True)
    result = solve_scene(scene, config)
    write_run_artifacts(result, out_dir)
    return result
