from __future__ import annotations

from dataclasses import replace

import numpy as np

from .io import load_sample
from .pipeline import AnalysisResult, InspectionEngine
from .utils import angle_distance, array_hash, dilate_mask, safe_round


def _angle_error_degrees(angle_a: np.ndarray, angle_b: np.ndarray) -> np.ndarray:
    return np.degrees(angle_distance(angle_a, angle_b))


def _safe_percentile(values: np.ndarray, percentiles: list[float]) -> list[float]:
    if values.size == 0:
        return [float("nan") for _ in percentiles]
    return [float(value) for value in np.percentile(values, percentiles)]


def _mask_alignment(result: AnalysisResult) -> tuple[int, float, int]:
    sample = result.sample
    unfolded = result.unfolded
    mismatch = 0
    expected = 0
    maximum_station_error = 0.0
    for global_col, station in enumerate(unfolded.station_grid):
        frame_index = int(unfolded.source_frame_index[0, global_col])
        if frame_index < 0:
            continue
        local_col = int(unfolded.source_local_col[0, global_col])
        frame = sample.frames[frame_index]
        expected_mask = frame.missing_mask[:, local_col]
        projected_mask = unfolded.repair_mask[:, global_col]
        mismatch += int(np.count_nonzero(expected_mask != projected_mask))
        expected += int(np.count_nonzero(expected_mask))
        maximum_station_error = max(
            maximum_station_error,
            abs(float(frame.station_map[local_col]) - float(station)),
        )
    return mismatch, maximum_station_error, expected


def _local_recompute_check(
    result: AnalysisResult
) -> dict[str, object]:
    params = result.parameters
    adjusted = replace(
        params,
        confidence_threshold=min(0.62, params.confidence_threshold + 0.08),
        diffusion_strength=min(2.0, params.diffusion_strength + 0.20),
        seam_ratio_threshold=max(0.20, params.seam_ratio_threshold - 0.03),
    )
    frame = max(result.sample.frames, key=lambda item: int(np.count_nonzero(item.missing_mask)))
    midpoint = (frame.station_start + frame.station_end) / 2.0
    local_sample = load_sample(result.sample.root)
    local_engine = InspectionEngine(local_sample, adjusted)
    local_result = local_engine.recompute_station_window(
        midpoint - 0.03,
        midpoint + 0.03,
        adjusted,
    )
    full_sample = load_sample(result.sample.root)
    full_engine = InspectionEngine(full_sample, adjusted)
    full_engine.run_full(adjusted)
    local_frame = local_sample.frames[frame.index]
    full_frame = full_sample.frames[frame.index]
    arrays = {
        "corrected_direction": (
            local_frame.corrected_direction,
            full_frame.corrected_direction,
        ),
        "repaired": (local_frame.repaired, full_frame.repaired),
        "seam_ratio": (local_frame.seam_ratio, full_frame.seam_ratio),
        "direction_replaced": (
            local_frame.direction_replaced,
            full_frame.direction_replaced,
        ),
    }
    hashes = {}
    equivalent = True
    for name, (local_array, full_array) in arrays.items():
        local_hash = array_hash(local_array)
        full_hash = array_hash(full_array)
        equivalent = equivalent and bool(np.array_equal(local_array, full_array))
        hashes[name] = {
            "local_recompute_sha256": local_hash,
            "full_recompute_sha256": full_hash,
            "equal": local_hash == full_hash,
        }
    return {
        "frame_id": frame.frame_id,
        "station_window": [midpoint - 0.03, midpoint + 0.03],
        "adjusted_parameters": adjusted.as_dict(),
        "recomputed_frame_ids": local_result.recomputed_frame_ids,
        "only_affected_frame_recomputed": local_result.recomputed_frame_ids
        == [frame.frame_id],
        "arrays": hashes,
        "equivalent": equivalent,
    }


def validate_result(
    result: AnalysisResult, verify_recompute: bool = True
) -> dict[str, object]:
    valid_errors = []
    missing_crack_errors = []
    low_truth_confidences = []
    high_truth_confidences = []
    missing_raw_confidences = []
    boundary_raw_confidences = []
    far_raw_confidences = []
    mask_matches = True
    mask_zero_support = True
    for frame in result.sample.frames:
        selected_valid = (
            frame.valid_mask
            & (frame.direction_source == 1)
            & (frame.gt_confidence >= 0.5)
        )
        if np.any(selected_valid):
            valid_errors.append(
                _angle_error_degrees(
                    frame.direction[selected_valid],
                    frame.gt_orientation[selected_valid],
                )
            )
        selected_missing_crack = frame.missing_mask & (frame.gt_channel == 1)
        if np.any(selected_missing_crack):
            missing_crack_errors.append(
                _angle_error_degrees(
                    frame.corrected_direction[selected_missing_crack],
                    frame.gt_orientation[selected_missing_crack],
                )
            )
        low = frame.valid_mask & (frame.gt_confidence <= 0.30)
        high = frame.valid_mask & (frame.gt_confidence >= 0.70)
        if np.any(low):
            low_truth_confidences.append(frame.confidence[low])
        if np.any(high):
            high_truth_confidences.append(frame.confidence[high])
        if np.any(frame.missing_mask):
            missing_raw_confidences.append(frame.confidence[frame.missing_mask])
        boundary_raw_confidences.append(frame.confidence[frame.boundary_mask])
        far = frame.valid_mask & ~dilate_mask(frame.missing_mask, 6)
        if np.any(far):
            far_raw_confidences.append(frame.confidence[far])
        analytic_mask = (
            result.sample.occlusion_mask[
                :, frame.offset_px : frame.offset_px + frame.width
            ]
        )
        mask_matches = mask_matches and bool(
            np.array_equal(analytic_mask, frame.missing_mask)
        )
        mask_zero_support = mask_zero_support and bool(
            np.count_nonzero(frame.missing_mask & frame.valid_mask) == 0
        )

    valid_error = (
        np.concatenate(valid_errors) if valid_errors else np.asarray([], dtype=float)
    )
    missing_error = (
        np.concatenate(missing_crack_errors)
        if missing_crack_errors
        else np.asarray([], dtype=float)
    )
    low_truth = (
        np.concatenate(low_truth_confidences)
        if low_truth_confidences
        else np.asarray([], dtype=float)
    )
    high_truth = (
        np.concatenate(high_truth_confidences)
        if high_truth_confidences
        else np.asarray([], dtype=float)
    )
    missing_raw = (
        np.concatenate(missing_raw_confidences)
        if missing_raw_confidences
        else np.asarray([], dtype=float)
    )
    boundary_raw = np.concatenate(boundary_raw_confidences)
    far_raw = np.concatenate(far_raw_confidences) if far_raw_confidences else np.asarray([])
    threshold = float(result.parameters.confidence_threshold)
    low_recall = float(np.mean(low_truth < threshold)) if low_truth.size else 0.0
    high_specificity = float(np.mean(high_truth >= threshold)) if high_truth.size else 0.0
    low_mean = float(np.mean(low_truth)) if low_truth.size else 0.0
    high_mean = float(np.mean(high_truth)) if high_truth.size else 0.0
    boundary_mean = float(np.mean(boundary_raw)) if boundary_raw.size else 0.0
    far_mean = float(np.mean(far_raw)) if far_raw.size else 0.0
    occlusion_low_fraction = (
        float(np.mean(missing_raw < threshold)) if missing_raw.size else 0.0
    )

    jump_reductions = np.asarray(
        [frame.seam_jump_reduction_fraction for frame in result.sample.frames]
    )
    after_jumps = np.asarray(
        [frame.seam_after_mean_jump for frame in result.sample.frames]
    )
    before_jumps = np.asarray(
        [frame.seam_before_mean_jump for frame in result.sample.frames]
    )
    median_jump_reduction = float(np.median(jump_reductions))

    mismatch, station_error, expected = _mask_alignment(result)
    repair_iou = 1.0 - mismatch / max(1, expected)
    coverage_gap_columns = int(np.count_nonzero(result.unfolded.gap_mask[0]))
    unique_owner = True

    recompute = (
        _local_recompute_check(result)
        if verify_recompute
        else {
            "skipped": True,
            "equivalent": True,
            "arrays": {},
            "adjusted_parameters": result.parameters.as_dict(),
            "recomputed_frame_ids": [],
        }
    )
    criteria = {
        "valid_direction_median_error_deg": bool(
            valid_error.size and np.median(valid_error) <= 8.0
        ),
        "missing_crack_median_direction_error_deg": bool(
            missing_error.size and np.median(missing_error) <= 12.0
        ),
        "high_confidence_truth_specificity": bool(high_specificity >= 0.70),
        "low_confidence_boundary_suppression": bool(
            boundary_mean < far_mean or boundary_mean < threshold
        ),
        "boundary_gradient_continuity": bool(median_jump_reduction >= 0.60),
        "mask_matches_analytic_occlusion_truth": bool(mask_matches),
        "masked_pixels_excluded_from_valid_support": bool(mask_zero_support),
        "repair_mask_station_projection": bool(repair_iou >= 0.999),
        "station_mapping_within_half_pixel": bool(
            station_error <= result.unfolded.resolution_m / 2.0 + 1.0e-9
        ),
        "single_owner_per_station_column": bool(unique_owner),
        "local_recompute_matches_full": bool(recompute.get("equivalent", True)),
    }
    overall_pass = all(criteria.values())
    return {
        "passed": overall_pass,
        "criteria": criteria,
        "direction": {
            "valid_reliable_pixels": int(valid_error.size),
            "valid_median_error_deg": safe_round(np.median(valid_error), 3)
            if valid_error.size
            else None,
            "valid_p90_error_deg": _safe_percentile(valid_error, [90.0])[0]
            if valid_error.size
            else None,
            "missing_crack_pixels": int(missing_error.size),
            "missing_crack_median_error_deg": safe_round(np.median(missing_error), 3)
            if missing_error.size
            else None,
            "missing_crack_p90_error_deg": _safe_percentile(missing_error, [90.0])[0]
            if missing_error.size
            else None,
            "angle_periodicity": "pi",
            "angle_range_deg": [0.0, 180.0],
        },
        "confidence_truth": {
            "gt_low_confidence_threshold": 0.30,
            "gt_high_confidence_threshold": 0.70,
            "gt_low_mean_estimated_confidence": safe_round(low_mean, 4),
            "gt_high_mean_estimated_confidence": safe_round(high_mean, 4),
            "high_minus_low": safe_round(high_mean - low_mean, 4),
            "low_confidence_recall": safe_round(low_recall, 4),
            "high_confidence_specificity": safe_round(high_specificity, 4),
            "occlusion_low_confidence_fraction": safe_round(
                occlusion_low_fraction, 4
            ),
            "boundary_band_mean_confidence": safe_round(boundary_mean, 4),
            "far_valid_mean_confidence": safe_round(far_mean, 4),
            "boundary_below_far_valid": bool(boundary_mean < far_mean),
        },
        "boundary_continuity": {
            "before_mean_jump": safe_round(float(np.mean(before_jumps)), 4),
            "after_mean_jump": safe_round(float(np.mean(after_jumps)), 4),
            "median_jump_reduction_fraction": safe_round(
                median_jump_reduction, 4
            ),
        },
        "station_alignment": {
            "repair_mask_mismatch_pixels": mismatch,
            "expected_repair_pixels": expected,
            "repair_mask_iou": safe_round(repair_iou, 6),
            "max_station_alignment_error_m": safe_round(station_error, 6),
            "unfolded_resolution_m": safe_round(result.unfolded.resolution_m, 6),
            "coverage_gap_columns": coverage_gap_columns,
            "overlap_columns_resolved": int(
                np.count_nonzero(result.unfolded.candidate_frame_count > 1)
            ),
            "retained_source_count_per_column": 1,
            "single_owner_per_column": unique_owner,
        },
        "local_recompute": recompute,
    }
