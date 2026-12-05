"""End-to-end estimation, refocus, focus scan and persistence pipeline."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import ESTIMATOR_VERSION, SYNTHESIS_VERSION, __version__
from .calibration import CalibrationResult, build_calibration
from .canonical import array_hash, canonical_json, stable_hash
from .config import CameraConfig, FocusConfig, load_camera, load_focus_config
from .estimator import (
    FrameRadiusResult,
    aggregate_estimates,
    build_bias_report,
    estimate_frame,
    estimate_sequence,
    format_estimate_text,
)
from .io_utils import atomic_save_npz, write_json, write_png_rgb, write_text
from .refocus import RefocusResult, synthesize_refocus
from .scan import FocusScanReport, analyze_focus_scan, frame_diagnostics_text
from .storage import ArtifactCache
from .validation import ValidationResult, validate_sequence


DECONVOLUTION_ITERATIONS = 10
MAX_TARGET_GAIN = 3.0


@dataclass
class PipelineResult:
    output_dir: Path
    validation: ValidationResult
    calibration: CalibrationResult
    estimates: list[FrameRadiusResult]
    refocus_results: dict[tuple[int, str], RefocusResult]
    scan: FocusScanReport
    cache_stats: dict[str, int]
    recomputed_estimate_keys: list[str] = field(default_factory=list)
    recomputed_synthesis_keys: list[str] = field(default_factory=list)
    comparison: dict[str, Any] | None = None


def execute_pipeline(
    sequence_dir: str | Path,
    camera_path: str | Path,
    focus_path: str | Path,
    output_dir: str | Path,
    *,
    seed: int = 20261206,
    use_cache: bool = True,
    force_recompute: bool = False,
    write_outputs: bool = True,
    change_hints: dict[str, Any] | None = None,
) -> PipelineResult:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    camera = load_camera(camera_path)
    focus = load_focus_config(focus_path)
    validation = validate_sequence(
        sequence_dir,
        camera,
        focus,
        write_report=output / "validation_report.json" if write_outputs else None,
    )
    if not validation.accepted:
        raise RuntimeError("no valid frames were accepted; see validation_report.json")

    calibration = build_calibration(seed=seed)
    calibration_signature = stable_hash(calibration.as_dict())
    if write_outputs:
        _write_calibration_outputs(output, calibration)

    cache = ArtifactCache(
        output / "cache", enabled=bool(use_cache and not force_recompute)
    )
    estimates: list[FrameRadiusResult] = []
    recomputed_estimates: list[str] = []
    estimate_keys_by_frame: dict[int, str] = {}
    for frame in validation.accepted:
        estimate_spec = {
            "frame_id": frame.frame_id,
            "image_hash": array_hash(frame.image),
            "mask_version": frame.mask_version,
            "layer_depths": [float(value) for value in frame.layer_depths],
            "layer_names": list(frame.layer_names),
            "estimator_version": ESTIMATOR_VERSION,
            "calibration_signature": calibration_signature,
        }
        estimate_key = cache.key("estimate", estimate_spec)
        estimate_keys_by_frame[frame.frame_id] = estimate_key
        cached_estimate = cache.load_estimate(estimate_key, estimate_spec)
        if cached_estimate is not None:
            cache.stats.estimate_hits += 1
            estimates.append(cached_estimate)
            continue
        cache.stats.estimate_misses += 1
        computed = estimate_frame(frame, calibration)
        cache.save_estimate(estimate_key, estimate_spec, computed)
        recomputed_estimates.append(estimate_key)
        estimates.append(computed)

    refocus_results: dict[tuple[int, str], RefocusResult] = {}
    recomputed_syntheses: list[str] = []
    for frame, estimate in zip(validation.accepted, estimates):
        for candidate in focus.candidates:
            synthesis_spec = {
                "frame_id": frame.frame_id,
                "focus_id": candidate.id,
                "focus_depth": float(candidate.depth),
                "target_layer": int(candidate.target_layer),
                "layer_depths": [float(value) for value in frame.layer_depths],
                "image_hash": array_hash(frame.image),
                "mask_version": frame.mask_version,
                "estimate_key": estimate_keys_by_frame[frame.frame_id],
                "calibration_signature": calibration_signature,
                "synthesis_version": SYNTHESIS_VERSION,
                "deconvolution_iterations": DECONVOLUTION_ITERATIONS,
                "max_target_gain": MAX_TARGET_GAIN,
            }
            synthesis_key = cache.key("refocus", synthesis_spec)
            cached = cache.load_refocus(synthesis_key, synthesis_spec)
            if cached is not None:
                cache.stats.synthesis_hits += 1
                refocus_results[(frame.frame_id, candidate.id)] = cached
                continue
            cache.stats.synthesis_misses += 1
            result = synthesize_refocus(
                frame,
                estimate,
                candidate,
                focus,
                calibration,
                deconvolution_iterations=DECONVOLUTION_ITERATIONS,
                max_target_gain=MAX_TARGET_GAIN,
            )
            cache.save_refocus(synthesis_key, synthesis_spec, result)
            recomputed_syntheses.append(synthesis_key)
            refocus_results[(frame.frame_id, candidate.id)] = result

    scan = analyze_focus_scan(
        validation.accepted, estimates, refocus_results, focus
    )
    result = PipelineResult(
        output_dir=output,
        validation=validation,
        calibration=calibration,
        estimates=estimates,
        refocus_results=refocus_results,
        scan=scan,
        cache_stats=cache.stats.as_dict(),
        recomputed_estimate_keys=recomputed_estimates,
        recomputed_synthesis_keys=recomputed_syntheses,
    )
    if write_outputs:
        _write_pipeline_outputs(
            result,
            camera,
            focus,
            seed=seed,
            sequence_dir=Path(sequence_dir),
            focus_signature_value=focus.signature,
            calibration_signature=calibration_signature,
            change_hints=change_hints,
        )
    return result


def compare_with_full_recompute(
    result: PipelineResult,
    focus: FocusConfig,
) -> dict[str, Any]:
    reference_estimates = estimate_sequence(result.validation, result.calibration)
    reference_results: dict[tuple[int, str], RefocusResult] = {}
    for frame, estimate in zip(result.validation.accepted, reference_estimates):
        for candidate in focus.candidates:
            reference_results[(frame.frame_id, candidate.id)] = synthesize_refocus(
                frame,
                estimate,
                candidate,
                focus,
                result.calibration,
                deconvolution_iterations=DECONVOLUTION_ITERATIONS,
                max_target_gain=MAX_TARGET_GAIN,
            )
    comparison = compare_refocus_maps(result.refocus_results, reference_results, focus)
    comparison["incremental_cache_stats"] = result.cache_stats
    comparison["compared_synthesis_records"] = len(reference_results)
    result.comparison = comparison
    write_json(result.output_dir / "incremental_comparison.json", comparison)
    write_text(result.output_dir / "incremental_comparison.txt", format_comparison(comparison))
    return comparison


def compare_refocus_maps(
    actual: dict[tuple[int, str], RefocusResult],
    reference: dict[tuple[int, str], RefocusResult],
    focus: FocusConfig,
) -> dict[str, Any]:
    missing = sorted(set(reference) - set(actual))
    extra = sorted(set(actual) - set(reference))
    frame_ids = sorted({key[0] for key in reference})
    candidate_order = list(focus.candidates)
    first_difference: dict[str, Any] | None = None
    all_exact = True
    differing_records = 0
    maximum_absolute_difference = 0.0
    total_differing_pixels = 0
    for frame_id in frame_ids:
        for candidate in candidate_order:
            key = (frame_id, candidate.id)
            if key not in actual or key not in reference:
                all_exact = False
                if first_difference is None:
                    first_difference = {
                        "frame_id": frame_id,
                        "focus_id": candidate.id,
                        "reason": "missing_record",
                    }
                continue
            left = np.asarray(actual[key].image, dtype=np.float32)
            right = np.asarray(reference[key].image, dtype=np.float32)
            if left.shape != right.shape:
                all_exact = False
                differing_records += 1
                if first_difference is None:
                    first_difference = {
                        "frame_id": frame_id,
                        "focus_id": candidate.id,
                        "reason": "shape_mismatch",
                        "actual_shape": list(left.shape),
                        "reference_shape": list(right.shape),
                    }
                continue
            delta = np.abs(left - right)
            differing_mask = left != right
            count = int(np.count_nonzero(differing_mask))
            if count:
                all_exact = False
                differing_records += 1
                total_differing_pixels += count
                record_max = float(delta.max())
                maximum_absolute_difference = max(maximum_absolute_difference, record_max)
                if first_difference is None:
                    coordinate = np.argwhere(differing_mask)
                    row, column, channel = coordinate[0].tolist()
                    first_difference = {
                        "frame_id": frame_id,
                        "focus_id": candidate.id,
                        "reason": "pixel_difference",
                        "coordinate": {
                            "row": int(row),
                            "column": int(column),
                            "channel": int(channel),
                        },
                        "actual_value": float(left[row, column, channel]),
                        "reference_value": float(right[row, column, channel]),
                        "record_max_abs_diff": record_max,
                    }
                    # Return the first differing frame in frame-id order but still
                    # count all records to express overall consistency.
    return {
        "schema_version": 1,
        "exact_pixel_equal": bool(all_exact and not missing and not extra),
        "conclusion": "pass_exact" if all_exact and not missing and not extra else "fail",
        "differing_records": differing_records,
        "total_differing_pixels": total_differing_pixels,
        "maximum_absolute_difference": maximum_absolute_difference,
        "missing_records": [
            {"frame_id": frame_id, "focus_id": focus_id} for frame_id, focus_id in missing
        ],
        "extra_records": [
            {"frame_id": frame_id, "focus_id": focus_id} for frame_id, focus_id in extra
        ],
        "first_difference": first_difference,
    }


def format_comparison(comparison: dict[str, Any]) -> str:
    lines = [
        "INCREMENTAL / FULL-RECOMPUTE PIXEL COMPARISON",
        f"exact_pixel_equal={comparison['exact_pixel_equal']}",
        f"conclusion={comparison['conclusion']}",
        f"compared_records={comparison.get('compared_synthesis_records', '-')}",
        f"differing_records={comparison['differing_records']}",
        f"total_differing_pixels={comparison['total_differing_pixels']}",
        f"max_abs_difference={comparison['maximum_absolute_difference']:.9g}",
    ]
    first = comparison.get("first_difference")
    if first:
        lines.append(
            "first_difference="
            + canonical_json(first)
        )
    else:
        lines.append("first_difference=none")
    return "\n".join(lines) + "\n"


def _write_calibration_outputs(output: Path, calibration: CalibrationResult) -> None:
    write_json(output / "calibration.json", calibration.as_dict())
    arrays: dict[str, np.ndarray] = {
        "feature_names": np.asarray(
            list(calibration.models[calibration.default_family].as_dict()["feature_names"])
        )
    }
    for family, model in calibration.models.items():
        prefix = f"{family}__"
        arrays[prefix + "truth_grid"] = model.truth_grid
        arrays[prefix + "median_prediction"] = model.median_prediction
        arrays[prefix + "median_bias"] = model.median_bias
        arrays[prefix + "pattern_predictions"] = model.pattern_predictions
        arrays[prefix + "reliable_range"] = np.asarray(model.reliable_range, dtype=np.float64)
        arrays[prefix + "feature_mean"] = model.feature_mean
        arrays[prefix + "feature_std"] = model.feature_std
        arrays[prefix + "coefficient"] = model.coefficient
        arrays[prefix + "pattern_names"] = np.asarray(model.pattern_names, dtype="U32")
    atomic_save_npz(output / "calibration_curves.npz", **arrays)


def _write_pipeline_outputs(
    result: PipelineResult,
    camera: CameraConfig,
    focus: FocusConfig,
    *,
    seed: int,
    sequence_dir: Path,
    focus_signature_value: str,
    calibration_signature: str,
    change_hints: dict[str, Any] | None,
) -> None:
    output = result.output_dir
    validation = result.validation
    estimates = result.estimates
    layer_names = focus.layer_names
    estimate_arrays = aggregate_estimates(estimates, layer_names)
    estimate_arrays["accepted_frame_ids"] = validation.frame_ids
    estimate_arrays["valid_masks"] = validation.valid_mask_stack()
    estimate_arrays["layer_valid_masks"] = validation.layer_valid_stack()
    estimate_arrays["mask_versions"] = np.asarray(
        [frame.mask_version for frame in validation.accepted], dtype="U64"
    )
    atomic_save_npz(output / "radius_estimates.npz", **estimate_arrays)
    atomic_save_npz(
        output / "valid_masks.npz",
        accepted_frame_ids=validation.frame_ids,
        accepted=np.ones(len(validation.accepted), dtype=bool),
        valid_masks=validation.valid_mask_stack(),
        layer_valid_masks=validation.layer_valid_stack(),
        mask_versions=np.asarray(
            [frame.mask_version for frame in validation.accepted], dtype="U64"
        ),
    )
    write_json(
        output / "frame_index.json",
        {
            "schema_version": 1,
            "camera_fingerprint": camera.fingerprint,
            "focus_signature": focus.signature,
            "accepted": [
                {
                    "row": row,
                    "frame_id": int(frame.frame_id),
                    "file": frame.path,
                    "mask_version": frame.mask_version,
                    "layer_depths": [float(value) for value in frame.layer_depths],
                    "focus_depth": float(frame.focus_depth),
                    "source_focus_signature_adjusted": bool(
                        any(
                            warning.frame_id == frame.frame_id
                            for warning in validation.warnings
                        )
                    ),
                }
                for row, frame in enumerate(validation.accepted)
            ],
            "rejected": [issue.as_dict() for issue in validation.issues],
            "warnings": [warning.as_dict() for warning in validation.warnings],
        },
    )
    bias_report = build_bias_report(estimates, layer_names)
    write_json(output / "radius_bias_report.json", bias_report)
    write_text(output / "radius_estimates.txt", format_estimate_text(estimates, layer_names))
    write_bias_csv(output / "radius_bias_report.csv", bias_report)

    for candidate in focus.candidates:
        candidate_dir = output / "refocus" / _safe_name(candidate.id)
        candidate_dir.mkdir(parents=True, exist_ok=True)
        images = []
        transitions = []
        weights = []
        metrics = []
        frame_ids = []
        for frame in validation.accepted:
            refocused = result.refocus_results[(frame.frame_id, candidate.id)]
            images.append(refocused.image)
            transitions.append(refocused.transition_mask)
            weights.append(refocused.layer_weights)
            metrics.append(
                {
                    "frame_id": frame.frame_id,
                    "image_file": f"frame_{frame.frame_id:04d}.png",
                    **refocused.metrics,
                }
            )
            frame_ids.append(frame.frame_id)
            write_png_rgb(
                candidate_dir / f"frame_{frame.frame_id:04d}.png",
                (refocused.image * 255.0 + 0.5).astype(np.uint8),
            )
            transition_rgb = np.repeat(
                (refocused.transition_mask[:, :, None] * 255.0 + 0.5).astype(np.uint8),
                3,
                axis=2,
            )
            write_png_rgb(
                candidate_dir / f"transition_{frame.frame_id:04d}.png",
                transition_rgb,
            )
        image_stack = np.stack(images, axis=0).astype(np.float32)
        transition_stack = np.stack(transitions, axis=0).astype(np.float32)
        weight_stack = np.stack(weights, axis=0).astype(np.float32)
        atomic_save_npz(
            candidate_dir / "sequence.npz",
            frame_ids=np.asarray(frame_ids, dtype=np.int64),
            images=image_stack,
            transition_masks=transition_stack,
            layer_weights=weight_stack,
            focus_id=np.asarray(candidate.id),
            focus_depth=np.asarray(candidate.depth, dtype=np.float32),
            target_layer=np.asarray(candidate.target_layer, dtype=np.int32),
        )
        write_json(
            candidate_dir / "index.json",
            {
                "schema_version": 1,
                "focus_candidate": candidate.as_dict(),
                "frame_order": frame_ids,
                "metrics": metrics,
                "sequence_file": "sequence.npz",
                "png_files": [metric["image_file"] for metric in metrics],
                "transition_png_files": [
                    f"transition_{frame_id:04d}.png" for frame_id in frame_ids
                ],
            },
        )

    write_json(output / "focus_scan_report.json", result.scan.data)
    write_text(output / "focus_scan_report.txt", result.scan.text)
    write_text(
        output / "frame_diagnostics.txt",
        frame_diagnostics_text(
            validation.accepted,
            estimates,
            result.refocus_results,
            focus,
            result.scan.data,
        ),
    )
    scope = _recompute_scope(result, focus, change_hints, change_hints is not None)
    write_json(output / "recompute_scope_report.json", scope)
    cache_entries = ArtifactCache(output / "cache").list_objects()
    run_manifest = {
        "schema_version": 1,
        "package_version": __version__,
        "estimator_version": ESTIMATOR_VERSION,
        "synthesis_version": SYNTHESIS_VERSION,
        "seed": int(seed),
        "sequence_dir": str(sequence_dir.resolve()),
        "camera": camera.as_dict(),
        "focus_signature": focus_signature_value,
        "calibration_signature": calibration_signature,
        "accepted_frames": len(validation.accepted),
        "rejected_entries": len(validation.issues),
        "validation_warnings": len(validation.warnings),
        "focus_candidates": [candidate.as_dict() for candidate in focus.candidates],
        "cache_stats": result.cache_stats,
        "persistence": {
            "cache_root": "cache",
            "cache_object_count": len(cache_entries),
            "newly_computed_objects": len(result.recomputed_estimate_keys)
            + len(result.recomputed_synthesis_keys),
            "recomputed_estimate_keys": result.recomputed_estimate_keys,
            "recomputed_synthesis_keys": result.recomputed_synthesis_keys,
        },
        "diagnostic_documents": [
            "validation_report.json",
            "radius_estimates.txt",
            "radius_bias_report.json",
            "focus_scan_report.txt",
            "frame_diagnostics.txt",
        ],
    }
    write_json(output / "run.json", run_manifest)
    cache_manifest = {
        "schema_version": 1,
        "entries": cache_entries,
    }
    write_json(output / "cache_manifest.json", cache_manifest)


def _recompute_scope(
    result: PipelineResult,
    focus: FocusConfig,
    change_hints: dict[str, Any] | None,
    hints_provided: bool,
) -> dict[str, Any]:
    frame_count = len(result.validation.accepted)
    candidate_count = len(focus.candidates)
    changed_focus = None
    changed_mask_frames: list[int] = []
    if change_hints:
        changed_focus = change_hints.get("focus_id")
        changed_mask_frames = [
            int(value) for value in change_hints.get("mask_frames", [])
        ]
    expected_estimates = len(changed_mask_frames)
    expected_synthesis = 0
    if changed_focus is not None:
        expected_synthesis += frame_count
    if changed_mask_frames:
        expected_synthesis += len(changed_mask_frames) * candidate_count
    if changed_focus is not None and changed_mask_frames:
        # Mask-frame synthesis is already covered once; the focus change adds the
        # remaining frames for that one candidate.
        expected_synthesis -= len(changed_mask_frames)
    actual_estimates = len(result.recomputed_estimate_keys)
    actual_synthesis = len(result.recomputed_synthesis_keys)
    return {
        "schema_version": 1,
        "change_hints_provided": bool(hints_provided),
        "changed_focus_id": changed_focus,
        "changed_mask_frames": changed_mask_frames,
        "cache_stats": result.cache_stats,
        "actual_recomputed_estimates": actual_estimates,
        "actual_recomputed_syntheses": actual_synthesis,
        "expected_recomputed_estimates": expected_estimates if hints_provided else None,
        "expected_recomputed_syntheses": expected_synthesis if hints_provided else None,
        "dependency_scope_matches": (
            actual_estimates == expected_estimates
            and actual_synthesis == expected_synthesis
            if hints_provided
            else None
        ),
    }


def write_bias_csv(path: Path, bias_report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "frame_id,layer_index,radius_estimate_px,radius_truth_px,bias_px,"
        "reliable,fallback_used,calibration_family"
    ]
    for entry in bias_report["layers"]:
        lines.append(
            ",".join(
                [
                    str(entry["frame_id"]),
                    str(entry["layer_index"]),
                    f"{entry['radius_estimate_px']:.9g}",
                    f"{entry['radius_truth_px']:.9g}",
                    f"{entry['bias_px']:.9g}",
                    "1" if entry["reliable"] else "0",
                    "1" if entry["fallback_used"] else "0",
                    str(entry["calibration_family"]),
                ]
            )
        )
    write_text(path, "\n".join(lines) + "\n")


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._")
    return cleaned or "focus"

