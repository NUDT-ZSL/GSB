"""Incremental recompute after a smoke-field or light-power revision
(requirement 7).

The pipeline is a deterministic linear / path-ledger computation, so a revision
can be propagated with exact dependency invalidation:

* smoke revision: grid cells whose field values changed are computed; only path
  rows traversing those cells are re-integrated; only receiver patches with a
  dirty incoming row and viewpoints coupled to changed patches / dirty view
  paths are re-composited; everything else is reused from the base run;
* power revision: the radiosity/synthesis/viewpoint operators are linear in
  the emission coefficients, so the cached per-lumen response vectors give the
  exact update ``x_new = x_old + DeltaP * response`` with zero path or
  radiosity recomputation.

In both cases an independent FULL recompute on the revised scene is performed
and every patch / viewpoint value is compared.
"""

from __future__ import annotations

import copy
import dataclasses
import math
from pathlib import Path
from typing import Any

import numpy as np

from .config import SolveConfig
from .pipeline import PipelineResult, solve_scene, write_run_artifacts
from .revisions import apply_power_revision, apply_smoke_exhaust, write_revised_scene
from .schema import load_scene
from .smoke_field import changed_cells, path_is_dirty
from .synthesis import composite_viewpoint, view_transmittance_matrix
from .transport import transmittance_matrix
from .visibility import build_recommendations, classify_segments
from .responses import compute_source_responses
from .report import write_csv, write_json


def _vector_diff(new: np.ndarray, full: np.ndarray, abs_tol: float) -> dict[str, Any]:
    new = np.asarray(new, float)
    full = np.asarray(full, float)
    abs_diff = np.abs(new - full)
    rel = abs_diff / np.maximum(np.abs(full), 1e-12)
    return {
        "max_abs_diff": float(abs_diff.max()),
        "argmax": int(abs_diff.argmax()),
        "max_rel_diff": float(rel.max()),
        "abs_tolerance": float(abs_tol),
        "passed": bool(abs_diff.max() <= abs_tol),
    }


def _two_round_patch_diff(base: PipelineResult, h_new: np.ndarray) -> list[dict[str, Any]]:
    rows = []
    for i, patch in enumerate(base.scene.patches):
        old = float(base.synth["H_smoke"][i])
        new = float(h_new[i])
        rows.append({"patch_id": patch.patch_id, "role": patch.role,
                     "H_smoke_round1_lux": old,
                     "H_smoke_round2_lux": new,
                     "delta_lux": new - old,
                     "relative_delta": (new - old) / max(abs(old), 1e-12)})
    return rows


def _two_round_view_diff(base: PipelineResult, e_new: np.ndarray) -> list[dict[str, Any]]:
    rows = []
    for v_idx, vp in enumerate(base.scene.viewpoints):
        old = float(base.e_smoke_view[v_idx])
        new = float(e_new[v_idx])
        rows.append({"vp_id": vp["vp_id"], "s_m": vp["s"],
                     "E_round1_lux": old, "E_round2_lux": new,
                     "delta_lux": new - old,
                     "relative_delta": (new - old) / max(abs(old), 1e-12)})
    return rows


def _recompute_affected_viewpoints(base: PipelineResult, b_smoke_new: np.ndarray,
                                    t_view_new: np.ndarray,
                                    affected_vp: list[int],
                                    config: SolveConfig) -> tuple[np.ndarray, list[dict[str, Any]]]:
    e_new = base.e_smoke_view.copy()
    details = list(base.view_details)
    arrays = base.patch_arrays
    for v in affected_vp:
        detail = composite_viewpoint(
            v, base.scene.viewpoints[v], arrays, b_smoke_new,
            t_view_new[v], base.wv[v], config)
        e_new[v] = detail["illuminance_lux"]
        details[v] = detail
    return e_new, details


# ---------------------------------------------------------------------------
# Smoke field revision
# ---------------------------------------------------------------------------

def incremental_smoke(base: PipelineResult, new_scene: Any,
                       config: SolveConfig) -> tuple[PipelineResult, PipelineResult, dict[str, Any]]:
    changed = changed_cells(base.scene.field, new_scene.field.beta)

    pair_table = copy.deepcopy(base.pair_table)
    view_table = copy.deepcopy(base.view_table)

    dirty_pair = np.array(
        [k for k, cells in enumerate(pair_table.cells)
         if path_is_dirty(cells, changed)], dtype=int)
    dirty_view = np.array(
        [k for k, cells in enumerate(view_table.cells)
         if path_is_dirty(cells, changed)], dtype=int)

    if dirty_pair.size:
        compute_transmittance_subset(pair_table, new_scene.field, config, dirty_pair)
    if dirty_view.size:
        compute_transmittance_subset(view_table, new_scene.field, config, dirty_view)

    t_mat = transmittance_matrix(len(base.scene.patches), pair_table)
    t_view = view_transmittance_matrix(view_table, len(base.scene.viewpoints),
                                        len(base.scene.patches))

    aff_patch = sorted({int(pair_table.pi[k]) for k in dirty_pair})
    f_mat = base.f_matrix
    b0 = base.rad.B
    h_new = base.synth["H_smoke"].copy()
    for i in aff_patch:
        h_new[i] = math.fsum(
            float(f_mat[i, j] * t_mat[i, j] * b0[j]) for j in range(f_mat.shape[1]))

    emission = base.patch_arrays["emission"]
    rho = base.patch_arrays["rho"]
    b_smoke_new = emission + rho * h_new

    aff_vp_set = {int(view_table.vi[k]) for k in dirty_view}
    for v in range(base.wv.shape[0]):
        if aff_patch and np.any(base.wv[v, aff_patch] > 1e-15):
            aff_vp_set.add(v)
    aff_vp = sorted(aff_vp_set)

    e_new, details_new = _recompute_affected_viewpoints(
        base, b_smoke_new, t_view, aff_vp, config)

    e_base = base.e_base_view
    segments = classify_segments(base.scene.viewpoints, e_new, e_base,
                                  config.visibility_threshold_lux)
    responses = compute_source_responses(
        f_mat, t_mat, base.wv, t_view, base.patch_arrays, base.scene.patches,
        base.scene.lights, config)
    recommendations = build_recommendations(
        segments, base.scene.viewpoints, base.scene.lights,
        responses["ViewResp"], e_new, e_base, config)

    weighted = f_mat * t_mat
    synth_new = dict(base.synth)
    synth_new.update({
        "H_smoke": h_new,
        "B_smoke": b_smoke_new,
        "weighted_transport": weighted,
        "H_direct_smoke": weighted @ emission,
        "H_indirect_smoke": weighted @ (rho * base.rad.H),
        "ratio_smoke_over_base": np.where(
            base.rad.H > 1e-12, h_new / np.maximum(base.rad.H, 1e-300), 1.0),
    })
    incr = dataclasses.replace(
        base, scene=new_scene, t_matrix=t_mat, t_view=t_view, synth=synth_new,
        e_smoke_view=e_new, view_details=details_new, segments=segments,
        recommendations=recommendations, responses=responses)

    full = solve_scene(new_scene, config)
    cmp_patch = _vector_diff(h_new, full.synth["H_smoke"], config.incr_patch_tol)
    cmp_view = _vector_diff(e_new, full.e_smoke_view, config.incr_view_tol)

    report = {
        "revision_type": "smoke_field",
        "old_smoke_version": base.scene.versions.get("smoke_version"),
        "new_smoke_version": new_scene.versions.get("smoke_version"),
        "changed_grid_cells": len(changed),
        "affected_scope": {
            "patches": [base.scene.patches[i].patch_id for i in aff_patch],
            "viewpoints": [base.scene.viewpoints[v]["vp_id"] for v in aff_vp],
            "dirty_pair_paths": int(dirty_pair.size),
            "dirty_view_paths": int(dirty_view.size),
        },
        "recompute_counts": {
            "total_patches": len(base.scene.patches),
            "recomputed_patches": len(aff_patch),
            "total_viewpoints": len(base.scene.viewpoints),
            "recomputed_viewpoints": len(aff_vp),
            "total_pair_paths": len(pair_table),
            "recomputed_pair_paths": int(dirty_pair.size),
            "total_view_paths": len(view_table),
            "recomputed_view_paths": int(dirty_view.size),
            "radiosity_reruns": 0,
        },
        "incremental_vs_full": {
            "patch_illuminance": cmp_patch,
            "viewpoint_illuminance": cmp_view,
            "passed": bool(cmp_patch["passed"] and cmp_view["passed"]),
        },
        "two_round_diff_patches": _two_round_patch_diff(base, h_new),
        "two_round_diff_viewpoints": _two_round_view_diff(base, e_new),
        "segments_round1_invisible": [s["segment_id"] for s in base.segments
                                       if s["status"] == "invisible"],
        "segments_round2_invisible": [s["segment_id"] for s in segments
                                       if s["status"] == "invisible"],
    }
    return incr, full, report


def compute_transmittance_subset(table: Any, field: Any, config: SolveConfig,
                                  subset: np.ndarray) -> None:
    from .transport import compute_transmittance
    compute_transmittance(table, field, config, subset=subset)


# ---------------------------------------------------------------------------
# Light power revision
# ---------------------------------------------------------------------------

def incremental_power(base: PipelineResult, new_scene: Any, light_id: str,
                      new_power_lm: float, config: SolveConfig
                      ) -> tuple[PipelineResult, PipelineResult, dict[str, Any]]:
    s_idx = next(i for i, light in enumerate(base.scene.lights)
                 if light["light_id"] == light_id)
    old_power = float(base.scene.lights[s_idx]["power_lm"])
    delta_p = float(new_power_lm) - old_power

    patch_resp = base.responses["PatchResp"][:, s_idx]
    view_resp = base.responses["ViewResp"][:, s_idx]
    fixture_idx = int(base.responses["fixture_indices"][s_idx])
    fixture = base.scene.patches[fixture_idx]
    area = float(base.scene.lights[s_idx].get("fixture_area") or fixture.area)
    g_s = base.responses["B_response"][s_idx]

    h_new = base.synth["H_smoke"] + delta_p * patch_resp
    b0_new = base.rad.B + (delta_p / area) * g_s
    h0_new = base.f_matrix @ b0_new

    emission_new = base.patch_arrays["emission"].copy()
    emission_new[fixture_idx] = float(new_power_lm / area)
    rho = base.patch_arrays["rho"]
    b_smoke_new = emission_new + rho * h_new
    e_new = base.e_smoke_view + delta_p * view_resp

    material = config.affect_rel_tol
    aff_patch = [i for i in range(len(base.scene.patches))
                 if abs(h_new[i] - base.synth["H_smoke"][i])
                 > material * max(1.0, abs(h_new[i]))]
    aff_vp = [v for v in range(len(base.scene.viewpoints))
              if abs(e_new[v] - base.e_smoke_view[v])
              > material * max(1.0, abs(e_new[v]))]

    details_new = list(base.view_details)
    arrays = base.patch_arrays
    for v in aff_vp:
        detail = composite_viewpoint(
            v, base.scene.viewpoints[v], arrays, b_smoke_new,
            base.t_view[v], base.wv[v], config)
        e_new[v] = detail["illuminance_lux"]
        details_new[v] = detail

    segments = classify_segments(new_scene.viewpoints, e_new,
                                 base.e_base_view + delta_p *
                                 (base.wv @ g_s / area),
                                 config.visibility_threshold_lux)
    recommendations = build_recommendations(
        segments, new_scene.viewpoints, new_scene.lights,
        base.responses["ViewResp"], e_new,
        base.e_base_view + delta_p * (base.wv @ g_s / area), config)

    rad_new = dataclasses.replace(base.rad, B=b0_new, H=h0_new,
                                  iterations=base.rad.iterations,
                                  converged=True)
    synth_new = dict(base.synth)
    synth_new.update({
        "H_smoke": h_new,
        "B_smoke": b_smoke_new,
        "ratio_smoke_over_base": np.where(
            h0_new > 1e-12, h_new / np.maximum(h0_new, 1e-300), 1.0),
    })
    incr = dataclasses.replace(
        base, scene=new_scene, rad=rad_new, synth=synth_new,
        e_smoke_view=e_new, view_details=details_new, segments=segments,
        recommendations=recommendations)

    full = solve_scene(new_scene, config)
    cmp_patch = _vector_diff(h_new, full.synth["H_smoke"], config.incr_patch_tol)
    cmp_view = _vector_diff(e_new, full.e_smoke_view, config.incr_view_tol)

    report = {
        "revision_type": "light_power",
        "light_id": light_id,
        "old_light_config_version": base.scene.versions.get("light_config_version"),
        "new_light_config_version": new_scene.versions.get("light_config_version"),
        "old_power_lm": old_power,
        "new_power_lm": float(new_power_lm),
        "delta_power_lm": delta_p,
        "affected_scope": {
            "patches": [base.scene.patches[i].patch_id for i in aff_patch],
            "viewpoints": [base.scene.viewpoints[v]["vp_id"] for v in aff_vp],
        },
        "recompute_counts": {
            "total_patches": len(base.scene.patches),
            "materially_affected_patches": len(aff_patch),
            "total_viewpoints": len(base.scene.viewpoints),
            "materially_affected_viewpoints": len(aff_vp),
            "paths_recomputed": 0,
            "radiosity_solves": 0,
            "response_vectors_reused": len(base.scene.lights),
        },
        "incremental_vs_full": {
            "patch_illuminance": cmp_patch,
            "viewpoint_illuminance": cmp_view,
            "passed": bool(cmp_patch["passed"] and cmp_view["passed"]),
        },
        "two_round_diff_patches": _two_round_patch_diff(base, h_new),
        "two_round_diff_viewpoints": _two_round_view_diff(base, e_new),
        "segments_round1_invisible": [s["segment_id"] for s in base.segments
                                       if s["status"] == "invisible"],
        "segments_round2_invisible": [s["segment_id"] for s in segments
                                       if s["status"] == "invisible"],
    }
    return incr, full, report


# ---------------------------------------------------------------------------
# Demo orchestration (writes reports + revised artefacts)
# ---------------------------------------------------------------------------

def run_smoke_revision_demo(base: PipelineResult, run_dir: str | Path,
                             config: SolveConfig, *,
                             exhaust_scale: float = 0.30) -> dict[str, Any]:
    run_path = Path(run_dir)
    rev_scene_dir = run_path / "scene_revisions" / "smoke_exhaust"
    new_scene, rev_info = apply_smoke_exhaust(base.scene, scale=exhaust_scale)
    write_revised_scene(new_scene, rev_scene_dir)

    _incr, full, report = incremental_smoke(base, new_scene, config)
    report["revision_info"] = rev_info
    write_json(run_path / "incremental_smoke.json", report)
    write_csv(run_path / "incremental_smoke_diff_patches.csv",
              report["two_round_diff_patches"])
    write_csv(run_path / "incremental_smoke_diff_viewpoints.csv",
              report["two_round_diff_viewpoints"])
    write_run_artifacts(full, run_path / "revision_smoke")
    return {
        "name": "incremental_smoke",
        "passed": report["incremental_vs_full"]["passed"],
        "metrics": {
            "patch_max_abs_diff": report["incremental_vs_full"]["patch_illuminance"]["max_abs_diff"],
            "view_max_abs_diff": report["incremental_vs_full"]["viewpoint_illuminance"]["max_abs_diff"],
            "changed_grid_cells": report["changed_grid_cells"],
            "recomputed_patches": report["recompute_counts"]["recomputed_patches"],
            "total_patches": report["recompute_counts"]["total_patches"],
            "recomputed_viewpoints": report["recompute_counts"]["recomputed_viewpoints"],
            "total_viewpoints": report["recompute_counts"]["total_viewpoints"],
            "dirty_pair_paths": report["affected_scope"]["dirty_pair_paths"],
            "dirty_view_paths": report["affected_scope"]["dirty_view_paths"],
            "round1_invisible": report["segments_round1_invisible"],
            "round2_invisible": report["segments_round2_invisible"],
            "revised_scene_dir": str(rev_scene_dir),
        },
        "report_path": str(run_path / "incremental_smoke.json"),
    }


def run_power_revision_demo(base: PipelineResult, run_dir: str | Path,
                             config: SolveConfig, *,
                             light_id: str = "L_CORNER",
                             new_power_lm: float = 4200.0) -> dict[str, Any]:
    run_path = Path(run_dir)
    rev_scene_dir = run_path / "scene_revisions" / "power_boost"
    new_scene, rev_info = apply_power_revision(base.scene, light_id, new_power_lm)
    write_revised_scene(new_scene, rev_scene_dir)

    _incr, full, report = incremental_power(base, new_scene, light_id,
                                             new_power_lm, config)
    report["revision_info"] = rev_info
    write_json(run_path / "incremental_power.json", report)
    write_csv(run_path / "incremental_power_diff_patches.csv",
              report["two_round_diff_patches"])
    write_csv(run_path / "incremental_power_diff_viewpoints.csv",
              report["two_round_diff_viewpoints"])
    write_run_artifacts(full, run_path / "revision_power")
    return {
        "name": "incremental_power",
        "passed": report["incremental_vs_full"]["passed"],
        "metrics": {
            "light_id": light_id,
            "old_power_lm": rev_info["old_power_lm"],
            "new_power_lm": new_power_lm,
            "patch_max_abs_diff": report["incremental_vs_full"]["patch_illuminance"]["max_abs_diff"],
            "view_max_abs_diff": report["incremental_vs_full"]["viewpoint_illuminance"]["max_abs_diff"],
            "materially_affected_patches": report["recompute_counts"]["materially_affected_patches"],
            "materially_affected_viewpoints": report["recompute_counts"]["materially_affected_viewpoints"],
            "paths_recomputed": 0,
            "radiosity_solves": 0,
            "round1_invisible": report["segments_round1_invisible"],
            "round2_invisible": report["segments_round2_invisible"],
            "revised_scene_dir": str(rev_scene_dir),
        },
        "report_path": str(run_path / "incremental_power.json"),
    }


def load_base_result_for_verify(scene_dir: str | Path,
                                 config: SolveConfig) -> PipelineResult:
    scene = load_scene(scene_dir, validate=True)
    return solve_scene(scene, config)
