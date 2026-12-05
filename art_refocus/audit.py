"""Acceptance-oriented audit and resume/incremental verification."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from .config import FocusConfig, load_camera, load_focus_config
from .io_utils import read_json, write_json, write_text
from .mutation import copy_inputs, perturb_mask_frame, update_focus_candidate
from .pipeline import (
    PipelineResult,
    compare_with_full_recompute,
    execute_pipeline,
)


def audit_pipeline_result(
    result: PipelineResult,
    focus: FocusConfig,
    *,
    sequence_dir: str | Path,
    camera_path: str | Path,
    focus_path: str | Path,
    seed: int,
    deep_checks: bool = False,
    existing_full_comparison: dict[str, Any] | None = None,
) -> dict[str, Any]:
    full_comparison = existing_full_comparison
    if full_comparison is None:
        full_comparison = compare_with_full_recompute(result, focus)

    estimates = result.estimates
    bias_arrays = np.asarray(
        [layer.bias for estimate in estimates for layer in estimate.layers],
        dtype=np.float64,
    )
    bias_arrays = bias_arrays[np.isfinite(bias_arrays)]
    absolute_bias = np.abs(bias_arrays)
    reliable = np.asarray(
        [layer.reliable for estimate in estimates for layer in estimate.layers],
        dtype=bool,
    )
    estimate_metrics = {
        "count": int(absolute_bias.size),
        "median_absolute_bias_px": float(np.median(absolute_bias)),
        "mean_absolute_bias_px": float(np.mean(absolute_bias)),
        "max_absolute_bias_px": float(np.max(absolute_bias)),
        "signed_bias_px": float(np.mean(bias_arrays)),
        "reliable_fraction": float(np.mean(reliable)),
    }
    estimate_ok = bool(
        estimate_metrics["median_absolute_bias_px"] <= 0.75
        and estimate_metrics["mean_absolute_bias_px"] <= 1.0
        and estimate_metrics["reliable_fraction"] >= 0.75
    )

    calibration_models = {}
    calibration_ok = True
    for family, model in result.calibration.models.items():
        family_ok = bool(
            model.monotonicity["strict"]
            and model.monotonicity["max_abs_bias"] <= 0.8
        )
        calibration_models[family] = {
            "monotonic": model.monotonicity["strict"],
            "max_abs_bias_px": model.monotonicity["max_abs_bias"],
            "bias_direction": model.monotonicity["bias_direction"],
            "reliable_range_px": list(model.reliable_range),
            "invalid_intervals": model.invalid_intervals,
            "passed": family_ok,
        }
        calibration_ok &= family_ok

    gains = []
    gains_eligible = []
    bg_ratios = []
    for key, refocused in result.refocus_results.items():
        if refocused.metrics.get("target_valid_pixels", 0) <= 0:
            continue
        gain = refocused.metrics.get("target_sharpness_gain_ratio", float("nan"))
        if np.isfinite(gain):
            gains.append(float(gain))
            target_radius = float(
                refocused.metrics.get("input_sigma", [0.0])[
                    int(refocused.metrics.get("target_layer", 0))
                ]
            )
            if target_radius > 0.5:
                gains_eligible.append(float(gain))
        bg_ratio = refocused.metrics.get(
            "background_high_frequency_ratio", float("nan")
        )
        if np.isfinite(bg_ratio):
            bg_ratios.append(float(bg_ratio))
    refocus_metrics = {
        "synthesis_count": len(result.refocus_results),
        "target_gain_median": float(np.median(gains)) if gains else None,
        "target_gain_min": float(np.min(gains)) if gains else None,
        "target_improved_fraction": (
            float(np.mean(np.asarray(gains) >= 1.0)) if gains else None
        ),
        "blurred_target_improved_fraction": (
            float(np.mean(np.asarray(gains_eligible) >= 1.0))
            if gains_eligible
            else None
        ),
        "background_controlled_fraction": (
            float(np.mean(np.asarray(bg_ratios) <= 1.12)) if bg_ratios else None
        ),
    }
    refocus_ok = bool(
        refocus_metrics["blurred_target_improved_fraction"] is not None
        and refocus_metrics["blurred_target_improved_fraction"] >= 0.85
        and refocus_metrics["background_controlled_fraction"] is not None
        and refocus_metrics["background_controlled_fraction"] >= 0.90
    )

    manifest = read_json(Path(sequence_dir) / "manifest.json")
    injected = sorted(int(value) for value in manifest.get("injected_mismatch_frames", []))
    detected = sorted(int(value) for value in result.scan.data["summary"]["outlier_frames"])
    if injected:
        hits = sorted(set(injected) & set(detected))
        false_positives = sorted(set(detected) - set(injected))
        scan_ok = bool(len(hits) == len(injected) and not false_positives)
        detection = {
            "injected_mismatch_frames": injected,
            "detected_mismatch_frames": detected,
            "hits": hits,
            "false_positives": false_positives,
            "recall": len(hits) / len(injected),
        }
    else:
        scan_ok = len(detected) == 0
        detection = {
            "injected_mismatch_frames": [],
            "detected_mismatch_frames": detected,
            "hits": [],
            "false_positives": [],
            "recall": 1.0,
        }

    candidate_choice = _recommend_focus_candidate(result, focus)
    resume_check = None
    incremental_check = None
    if deep_checks:
        resume_check = run_resume_verification(
            sequence_dir,
            camera_path,
            focus_path,
            result.output_dir,
            seed=seed,
        )
        incremental_check = run_incremental_change_verification(
            sequence_dir,
            camera_path,
            focus_path,
            result.output_dir,
            seed=seed,
        )
    resume_ok = None if resume_check is None else bool(resume_check["passed"])
    incremental_ok = None if incremental_check is None else bool(incremental_check["passed"])
    full_ok = bool(full_comparison.get("exact_pixel_equal"))
    validation_ok = bool(len(result.validation.issues) == 0)
    all_ok = bool(
        estimate_ok
        and calibration_ok
        and refocus_ok
        and scan_ok
        and full_ok
        and validation_ok
        and (resume_ok is not False)
        and (incremental_ok is not False)
    )
    report = {
        "schema_version": 1,
        "status": "pass" if all_ok else "fail",
        "validation": {
            "accepted_frames": len(result.validation.accepted),
            "rejected_entries": len(result.validation.issues),
            "passed": validation_ok,
        },
        "radius_estimation": {
            **estimate_metrics,
            "passed": estimate_ok,
        },
        "calibration": {
            "models": calibration_models,
            "passed": calibration_ok,
        },
        "refocus": {
            **refocus_metrics,
            "passed": refocus_ok,
        },
        "focus_scan": {
            **detection,
            "detected_warnings": result.scan.data["summary"].get(
                "quality_warning_frames", []
            ),
            "passed": scan_ok,
        },
        "full_recompute_pixel_check": {
            "passed": full_ok,
            "conclusion": full_comparison.get("conclusion"),
            "first_difference": full_comparison.get("first_difference"),
            "different_pixels": full_comparison.get("total_differing_pixels"),
        },
        "resume_check": resume_check,
        "incremental_change_check": incremental_check,
        "focus_recommendation": candidate_choice,
        "exhibition_decision": (
            (
                "exclude flagged source frames, then retain recommended focus candidate"
                if detected
                else "retain recommended focus candidate"
            )
            if all_ok
            else "hold: resolve failed checks or exclude flagged frames"
        ),
    }
    write_json(result.output_dir / "audit_report.json", report)
    write_text(result.output_dir / "audit_report.txt", format_audit(report))
    return report


def run_resume_verification(
    sequence_dir: str | Path,
    camera_path: str | Path,
    focus_path: str | Path,
    output_dir: str | Path,
    *,
    seed: int,
) -> dict[str, Any]:
    sandbox = Path(tempfile.mkdtemp(prefix="resume_check_", dir=output_dir))
    try:
        cache_dir = sandbox / "cache"
        first = execute_pipeline(
            sequence_dir,
            camera_path,
            focus_path,
            sandbox,
            seed=seed,
            use_cache=True,
            write_outputs=False,
        )
        if not first.recomputed_estimate_keys or not first.recomputed_synthesis_keys:
            raise RuntimeError("resume check did not create both cache layers")
        removed = [
            cache_dir / "objects" / "estimate" / f"{first.recomputed_estimate_keys[0]}.npz",
            cache_dir
            / "objects"
            / "refocus"
            / f"{first.recomputed_synthesis_keys[-1]}.npz",
        ]
        for path in removed:
            path.unlink(missing_ok=False)
        resumed = execute_pipeline(
            sequence_dir,
            camera_path,
            focus_path,
            sandbox,
            seed=seed,
            use_cache=True,
            write_outputs=False,
        )
        focus = load_focus_config(focus_path)
        comparison = compare_with_full_recompute(resumed, focus)
        expected_estimate_misses = 1
        expected_synthesis_misses = 1
        stats_ok = (
            resumed.cache_stats["estimate_misses"] == expected_estimate_misses
            and resumed.cache_stats["synthesis_misses"] == expected_synthesis_misses
            and resumed.cache_stats["estimate_hits"] == len(resumed.estimates) - 1
            and resumed.cache_stats["synthesis_hits"]
            == len(resumed.refocus_results) - 1
        )
        return {
            "passed": bool(stats_ok and comparison["exact_pixel_equal"]),
            "removed_cache_objects": 2,
            "resumed_cache_stats": resumed.cache_stats,
            "expected_misses": {
                "estimate": expected_estimate_misses,
                "synthesis": expected_synthesis_misses,
            },
            "full_recompute_comparison": comparison,
        }
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def run_incremental_change_verification(
    sequence_dir: str | Path,
    camera_path: str | Path,
    focus_path: str | Path,
    output_dir: str | Path,
    *,
    seed: int,
) -> dict[str, Any]:
    sandbox = Path(tempfile.mkdtemp(prefix="incremental_check_", dir=output_dir))
    try:
        input_dir = sandbox / "inputs"
        target_sequence, target_camera, target_focus = copy_inputs(
            sequence_dir, camera_path, focus_path, input_dir
        )
        run_dir = sandbox / "run"
        first = execute_pipeline(
            target_sequence,
            target_camera,
            target_focus,
            run_dir,
            seed=seed,
            use_cache=True,
            write_outputs=False,
        )
        focus = load_focus_config(target_focus)
        middle = focus.candidates[len(focus.candidates) // 2]
        new_depth = float(min(0.94, middle.depth + 0.045))
        focus_mutation = update_focus_candidate(
            target_focus,
            target_sequence,
            middle.id,
            new_depth=new_depth,
            sync_embedded=False,
        )
        changed_frame = first.validation.accepted[min(1, len(first.validation.accepted) - 1)]
        mask_mutation = perturb_mask_frame(
            target_sequence,
            changed_frame.frame_id,
            min(1, changed_frame.layer_count - 1),
        )
        hints = {
            "focus_id": middle.id,
            "mask_frames": [changed_frame.frame_id],
        }
        updated_focus = load_focus_config(target_focus)
        second = execute_pipeline(
            target_sequence,
            target_camera,
            target_focus,
            run_dir,
            seed=seed,
            use_cache=True,
            write_outputs=True,
            change_hints=hints,
        )
        comparison = compare_with_full_recompute(second, updated_focus)
        frame_count = len(second.validation.accepted)
        candidate_count = len(updated_focus.candidates)
        expected_synthesis = frame_count + candidate_count - 1
        scope = read_json(run_dir / "recompute_scope_report.json")
        expected_estimate = 1
        scope_ok = (
            second.cache_stats["estimate_misses"] == expected_estimate
            and second.cache_stats["synthesis_misses"] == expected_synthesis
            and second.cache_stats["estimate_hits"] == frame_count - expected_estimate
            and second.cache_stats["synthesis_hits"]
            == frame_count * candidate_count - expected_synthesis
            and bool(scope["dependency_scope_matches"])
        )
        return {
            "passed": bool(scope_ok and comparison["exact_pixel_equal"]),
            "changed_focus": focus_mutation,
            "changed_mask": mask_mutation,
            "change_hints": hints,
            "cache_stats_after_change": second.cache_stats,
            "expected_estimate_misses": expected_estimate,
            "expected_synthesis_misses": expected_synthesis,
            "dependency_scope_matches": bool(scope["dependency_scope_matches"]),
            "full_recompute_comparison": comparison,
        }
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def _recommend_focus_candidate(
    result: PipelineResult, focus: FocusConfig
) -> dict[str, Any]:
    options = []
    for candidate in focus.candidates:
        gains = []
        bg = []
        for frame in result.validation.accepted:
            refocused = result.refocus_results[(frame.frame_id, candidate.id)]
            gain = float(refocused.metrics.get("target_sharpness_gain_ratio", float("nan")))
            if np.isfinite(gain):
                gains.append(gain)
            ratio = float(
                refocused.metrics.get("background_high_frequency_ratio", float("nan"))
            )
            if np.isfinite(ratio):
                bg.append(ratio)
        options.append(
            {
                "focus_id": candidate.id,
                "label": candidate.label,
                "target_layer": focus.layer_names[candidate.target_layer],
                "median_target_gain": float(np.median(gains)) if gains else None,
                "background_controlled_fraction": (
                    float(np.mean(np.asarray(bg) <= 1.12)) if bg else None
                ),
            }
        )
    viable = [
        option
        for option in options
        if option["median_target_gain"] is not None
        and option["median_target_gain"] >= 1.0
        and (
            option["background_controlled_fraction"] is None
            or option["background_controlled_fraction"] >= 0.9
        )
    ]
    winner = max(
        viable,
        key=lambda option: (
            option["median_target_gain"] or 0.0,
            option["background_controlled_fraction"] or 0.0,
        ),
        default=None,
    )
    return {
        "options": options,
        "recommended_focus_id": None if winner is None else winner["focus_id"],
        "reason": "highest median target clarity gain with controlled background diffusion",
    }


def format_audit(report: dict[str, Any]) -> str:
    lines = [
        "EXHIBITION PIPELINE AUDIT",
        f"status={report['status']}",
        f"decision={report['exhibition_decision']}",
        "",
        f"[{'PASS' if report['validation']['passed'] else 'FAIL'}] validation "
        f"accepted={report['validation']['accepted_frames']} "
        f"rejected={report['validation']['rejected_entries']}",
        f"[{'PASS' if report['radius_estimation']['passed'] else 'FAIL'}] radius estimation "
        f"median_abs={report['radius_estimation']['median_absolute_bias_px']:.3f}px "
        f"mean_abs={report['radius_estimation']['mean_absolute_bias_px']:.3f}px "
        f"reliable={report['radius_estimation']['reliable_fraction']:.1%}",
        f"[{'PASS' if report['calibration']['passed'] else 'FAIL'}] calibration monotonicity",
    ]
    for family, model in report["calibration"]["models"].items():
        lines.append(
            f"  {family}: monotonic={model['monotonic']} "
            f"bias={model['max_abs_bias_px']:.3f}px "
            f"reliable_range={model['reliable_range_px']}"
        )
    refocus = report["refocus"]
    lines.append(
        f"[{'PASS' if refocus['passed'] else 'FAIL'}] refocus "
        f"median_gain={refocus['target_gain_median']} "
        f"blurred_target_improved={refocus['blurred_target_improved_fraction']} "
        f"background_controlled={refocus['background_controlled_fraction']}"
    )
    scan = report["focus_scan"]
    lines.append(
        f"[{'PASS' if scan['passed'] else 'FAIL'}] focus scan "
        f"injected={scan['injected_mismatch_frames']} "
        f"detected={scan['detected_mismatch_frames']} "
        f"false_positives={scan['false_positives']}"
    )
    full = report["full_recompute_pixel_check"]
    lines.append(
        f"[{'PASS' if full['passed'] else 'FAIL'}] full recompute pixel check "
        f"different_pixels={full['different_pixels']} "
        f"first_difference={full['first_difference']}"
    )
    if report["resume_check"] is not None:
        lines.append(
            f"[{'PASS' if report['resume_check']['passed'] else 'FAIL'}] resume from "
            f"versioned cache {report['resume_check']['resumed_cache_stats']}"
        )
    if report["incremental_change_check"] is not None:
        check = report["incremental_change_check"]
        lines.append(
            f"[{'PASS' if check['passed'] else 'FAIL'}] local mask/focus change "
            f"stats={check['cache_stats_after_change']} "
            f"expected_synthesis={check['expected_synthesis_misses']}"
        )
    recommendation = report["focus_recommendation"]
    lines.append(
        f"recommended_focus={recommendation['recommended_focus_id']} "
        f"({recommendation['reason']})"
    )
    lines.append("")
    return "\n".join(lines)

