"""Acceptance verification against the generator's analytic references."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from . import (
    BLUR_FAST_MAE_TOL_255,
    BLUR_FAST_P99_TOL_255,
    EXIT_ACCEPTANCE,
    MV_CONFIDENCE_MIN_MEAN,
    MV_LEN_TOL_ABS_PX,
    QUANT_STEP_255,
    TOOL,
    VERSION,
)
from .inject import run_suite
from .pipeline import run_incremental_demo
from .schema import load_bundle
from .store import RunStore

ACCEPTANCE_SCHEMA = "robotblur-acceptance/v1"


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def verify_run(samples_dir: str | Path, run_dir: str | Path, *,
               run_incremental_check: bool = True,
               run_injection_check: bool = True,
               incremental_work_dir: str | Path | None = None,
               injection_work_dir: str | Path | None = None
               ) -> dict[str, Any]:
    samples_path = Path(samples_dir)
    run_path = Path(run_dir)
    bundle = load_bundle(samples_path)
    store = RunStore(run_path)
    if not store.exists():
        raise FileNotFoundError(f"run store manifest not found in {run_path}")
    store_manifest = store.load_manifest()
    config = store_manifest.get("config", {})
    fast_tol = float(config.get("blur_fast_mae_tol_255", BLUR_FAST_MAE_TOL_255))
    mv_tol = float(config.get("mv_len_tol_abs_px", MV_LEN_TOL_ABS_PX))
    fast_path_px = float(config.get("fast_path_px", 5.0))
    step_px = float(config.get("step_px", 1.0))
    max_samples = int(config.get("max_samples", 32))

    arrays = store.load_arrays()
    blur = arrays["blur"]
    color = arrays["color"]
    mv = arrays["motion_vectors"]
    confidence = arrays["motion_confidence"]
    counts = arrays["sampling_counts"]
    paths = arrays["path_length"]
    truth = bundle.truth

    checks: dict[str, Any] = {}

    # 1) motion vector vs analytic joint-omega projection ------------------
    exp_len = np.linalg.norm(bundle.flow_expected, axis=-1)
    kern_len = np.linalg.norm(mv, axis=-1)
    mv_mask = bundle.dynamic & (exp_len >= 0.5)
    length_diff = np.abs(kern_len - exp_len)
    vector_err = np.linalg.norm(mv - bundle.flow_expected, axis=-1)
    mv_max_diff = float(length_diff[mv_mask].max()) if mv_mask.any() else 0.0
    mv_mean_diff = float(length_diff[mv_mask].mean()) if mv_mask.any() else 0.0
    conf_dynamic = float(confidence[bundle.dynamic].mean())
    checks["motion_vector"] = {
        "tolerance_abs_px": mv_tol,
        "checked_pixels": int(mv_mask.sum()),
        "length_max_abs_diff_px": round(mv_max_diff, 6),
        "length_mean_abs_diff_px": round(mv_mean_diff, 6),
        "vector_endpoint_mean_px": round(float(vector_err[mv_mask].mean()), 6)
        if mv_mask.any() else 0.0,
        "confidence_mean_dynamic": round(conf_dynamic, 5),
        "confidence_min_required": MV_CONFIDENCE_MIN_MEAN,
        "passed": bool(mv_max_diff <= mv_tol and conf_dynamic >= MV_CONFIDENCE_MIN_MEAN),
    }

    # 2) blur vs analytic truth in the fast-motion region ------------------
    fast = bundle.path_expected >= fast_path_px
    err_u8 = np.abs(blur.astype(np.int16) - truth.astype(np.int16))
    fast_errors = err_u8[fast]
    mae_fast = float(fast_errors.mean()) if fast_errors.size else 0.0
    p99_fast = float(np.percentile(fast_errors, 99)) if fast_errors.size else 0.0
    mae_all = float(err_u8.mean())
    per_frame_mae = []
    for f in range(bundle.n_frames):
        mask_f = fast[f]
        per_frame_mae.append({
            "frame": f,
            "fast_pixels": int(mask_f.sum()),
            "mae_fast_255": round(float(err_u8[f][mask_f].mean()), 3)
            if mask_f.any() else None,
            "mae_all_255": round(float(err_u8[f].mean()), 3),
        })
    checks["blur_truth_mae"] = {
        "fast_definition": f"analytic full-exposure path length >= {fast_path_px} px",
        "fast_pixels": int(fast.sum()),
        "mae_fast_255": round(mae_fast, 3),
        "mae_fast_tol_255": fast_tol,
        "p99_fast_255": round(p99_fast, 2),
        "p99_fast_tol_255": BLUR_FAST_P99_TOL_255,
        "mae_all_255": round(mae_all, 3),
        "per_frame": per_frame_mae,
        "passed": bool(mae_fast <= fast_tol and p99_fast <= BLUR_FAST_P99_TOL_255),
    }

    # 3) static / slow single-sample colour exactness ---------------------
    single = counts == 1
    exact_match = bool(single.any() and np.array_equal(blur[single], color[single]))
    static_diff = int(np.abs(blur[single].astype(np.int16)
                             - color[single].astype(np.int16)).max()) if single.any() else 0
    slow_mask = bundle.path_expected <= step_px
    slow_single_consistent = bool(np.all(counts[slow_mask] == 1))
    checks["static_exactness"] = {
        "single_sample_pixels": int(single.sum()),
        "max_abs_color_diff_255": static_diff,
        "quantization_step_255": QUANT_STEP_255,
        "byte_identical_to_keyframe": exact_match,
        "slow_pixels_with_single_sample": int(slow_mask.sum()),
        "slow_mask_consistent": slow_single_consistent,
        "passed": bool(exact_match and static_diff <= QUANT_STEP_255
                       and slow_single_consistent),
    }

    # 4) adaptive sampling threshold attainment -------------------------
    achieved = paths / np.maximum(counts, 1)
    under = achieved > step_px + 1e-9
    under_fast = under & fast
    cap_hit = int((counts >= max_samples).sum())
    checks["sampling_threshold"] = {
        "step_px": step_px,
        "max_samples": max_samples,
        "counts_min": int(counts.min()),
        "counts_max": int(counts.max()),
        "cap_hit_pixels": cap_hit,
        "under_sampled_pixels": int(under.sum()),
        "under_sampled_fast_pixels": int(under_fast.sum()),
        "distribution_file": "sampling_distribution.json",
        "passed": bool(under_fast.sum() == 0 and counts.max() <= max_samples),
    }

    # 5) persistence + incremental recompute consistency ------------------
    persistence_files = {key: (run_path / meta["file"]).is_file()
                         for key, meta in store_manifest.get("arrays", {}).items()
                         if isinstance(meta, dict) and "file" in meta}
    persistence_ok = all(persistence_files.values()) and store.exists()
    incremental_doc: dict[str, Any] | None = None
    if run_incremental_check:
        work_dir = Path(incremental_work_dir) if incremental_work_dir \
            else run_path.parent / "verify_incremental"
        incremental_doc = run_incremental_demo(samples_path, work_dir)
        inc_passed = bool(incremental_doc["passed"])
        scenario_summary = [
            {
                "scenario": s["scenario"],
                "changed_fields": s["changed_config_fields"],
                "affected_frames": s["affected_frames"],
                "recomputed_pixels": s["recomputed_pixels"],
                "reused_pixels": s["reused_pixels"],
                "recomputed_fraction": s["recomputed_fraction"],
                "pixel_identical": s["comparison"]["pixel_identical"],
                "arrays_checked": {k: v.get("identical")
                                   for k, v in s["comparison"]["arrays"].items()
                                   if isinstance(v, dict) and "identical" in v},
                "passed": s["passed"],
            }
            for s in incremental_doc["scenarios"]
        ]
    else:
        inc_passed = True
        scenario_summary = []
    checks["persistence_incremental"] = {
        "persisted_artifacts_present": persistence_ok,
        "artifacts": persistence_files,
        "scenarios": scenario_summary,
        "report": str((Path(incremental_work_dir) if incremental_work_dir
                       else run_path.parent / "verify_incremental")
                      / "incremental_consistency.json")
        if run_incremental_check else None,
        "passed": bool(persistence_ok and inc_passed),
    }

    # 6) error injection suite --------------------------------------------
    injection_doc: dict[str, Any] | None = None
    if run_injection_check:
        inj_dir = Path(injection_work_dir) if injection_work_dir \
            else run_path.parent / "injection_verify"
        injection_doc = run_suite(inj_dir, samples_dir=samples_path)
        injection_summary = [
            {"case": item["case"], "expected_code": item["expected_code"],
             "observed_code": item["observed_code"], "exit_code": item["exit_code"],
             "matched": item["matched"]}
            for item in injection_doc["cases"]
        ]
        injection_passed = bool(injection_doc["passed"])
    else:
        injection_summary = []
        injection_passed = True
    checks["error_injection"] = {
        "cases": injection_summary,
        "report": str((Path(injection_work_dir) if injection_work_dir
                       else run_path.parent / "injection_verify")
                      / "injection_report.json")
        if run_injection_check else None,
        "passed": injection_passed,
    }

    overall = all(bool(check.get("passed")) for check in checks.values())
    acceptance = {
        "schema": ACCEPTANCE_SCHEMA,
        "tool": TOOL,
        "tool_version": VERSION,
        "run_dir": str(run_path.resolve()),
        "samples_dir": str(samples_path.resolve()),
        "seed": bundle.manifest.get("seed"),
        "camera_view": bundle.manifest.get("camera_view"),
        "config_hash": store_manifest.get("config_hash"),
        "config": config,
        "checks": checks,
        "passed": overall,
        "exit_code": 0 if overall else EXIT_ACCEPTANCE,
    }
    (run_path / "acceptance.json").write_text(
        json.dumps(acceptance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return acceptance


def format_acceptance_summary(doc: dict[str, Any]) -> str:
    lines = ["=== robotblur acceptance ==="]
    for name, check in doc["checks"].items():
        mark = "PASS" if check.get("passed") else "FAIL"
        lines.append(f"[{mark}] {name}")
    mv = doc["checks"]["motion_vector"]
    lines.append(f"  MV length max diff = {mv['length_max_abs_diff_px']} px "
                 f"(tol {mv['tolerance_abs_px']}), conf mean = "
                 f"{mv['confidence_mean_dynamic']}")
    bt = doc["checks"]["blur_truth_mae"]
    lines.append(f"  blur MAE fast = {bt['mae_fast_255']}/255 "
                 f"(tol {bt['mae_fast_tol_255']}), p99 = {bt['p99_fast_255']}")
    st = doc["checks"]["static_exactness"]
    lines.append(f"  single-sample pixels = {st['single_sample_pixels']}, "
                 f"max color diff = {st['max_abs_color_diff_255']}/255 "
                 f"byte-identical = {st['byte_identical_to_keyframe']}")
    sm = doc["checks"]["sampling_threshold"]
    lines.append(f"  counts max = {sm['counts_max']}, under-sampled fast = "
                 f"{sm['under_sampled_fast_pixels']}")
    inc = doc["checks"]["persistence_incremental"]
    for scenario in inc.get("scenarios", []):
        lines.append(f"  incremental {scenario['scenario']}: identical="
                     f"{scenario['pixel_identical']}, recomputed "
                     f"{scenario['recomputed_pixels']}/{doc['config'].get('n_frames','?')}")
    inj = doc["checks"]["error_injection"]
    for case in inj.get("cases", []):
        lines.append(f"  injection {case['case']}: {case['observed_code']} "
                     f"exit={case['exit_code']} matched={case['matched']}")
    lines.append(f"OVERALL: {'PASS' if doc['passed'] else 'FAIL'} "
                 f"(report: {Path(doc['run_dir']) / 'acceptance.json'})")
    return "\n".join(lines)
