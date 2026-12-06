from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

import cv2
import numpy as np

from .config import ProcessingConfig
from .features import MatchSet
from .io_utils import bbox_dict, bbox_from_mask, matrix_to_list


@dataclass
class HomographyEstimate:
    homography: np.ndarray | None
    inlier_mask: np.ndarray
    inlier_indices: np.ndarray
    candidate_errors: np.ndarray
    inlier_errors: np.ndarray
    record: Dict[str, object]


def _apply_homography(matrix: np.ndarray, points: np.ndarray) -> np.ndarray:
    points = np.asarray(points, dtype=np.float64)
    homogeneous = np.concatenate([points, np.ones((points.shape[0], 1))], axis=1)
    projected = homogeneous @ matrix.T
    denominator = projected[:, 2:3]
    denominator = np.where(np.abs(denominator) < 1e-12, np.nan, denominator)
    return projected[:, :2] / denominator


def reprojection_errors(
    homography: np.ndarray,
    frame_points: np.ndarray,
    reference_points: np.ndarray,
) -> np.ndarray:
    projected = _apply_homography(homography, frame_points)
    return np.linalg.norm(projected - reference_points, axis=1)


def estimate_homography(
    matches: MatchSet,
    config: ProcessingConfig,
) -> HomographyEstimate:
    if len(matches) < config.min_candidate_matches:
        empty_mask = np.zeros((len(matches),), dtype=bool)
        empty_errors = np.full((len(matches),), np.nan, dtype=np.float64)
        return HomographyEstimate(
            homography=None,
            inlier_mask=empty_mask,
            inlier_indices=np.empty((0,), dtype=np.int64),
            candidate_errors=empty_errors,
            inlier_errors=np.empty((0,), dtype=np.float64),
            record={
                "homography": None,
                "inlier_count": 0,
                "inlier_indices": [],
                "reason": f"candidate matches below minimum ({len(matches)} < {config.min_candidate_matches})",
            },
        )

    homography, inlier_mask = cv2.findHomography(
        matches.frame_points.astype(np.float64),
        matches.reference_points.astype(np.float64),
        cv2.RANSAC,
        float(config.ransac_threshold_px),
        maxIters=int(config.ransac_max_iterations),
        confidence=float(config.ransac_confidence),
    )
    if homography is None or inlier_mask is None:
        empty_mask = np.zeros((len(matches),), dtype=bool)
        return HomographyEstimate(
            homography=None,
            inlier_mask=empty_mask,
            inlier_indices=np.empty((0,), dtype=np.int64),
            candidate_errors=np.full((len(matches),), np.nan, dtype=np.float64),
            inlier_errors=np.empty((0,), dtype=np.float64),
            record={
                "homography": None,
                "inlier_count": 0,
                "inlier_indices": [],
                "reason": "RANSAC did not find a valid homography",
            },
        )

    homography = np.asarray(homography, dtype=np.float64)
    homography /= homography[2, 2]
    inlier_mask = inlier_mask.astype(bool).ravel()
    inlier_indices = np.flatnonzero(inlier_mask)
    candidate_errors = reprojection_errors(
        homography, matches.frame_points, matches.reference_points
    )
    inlier_errors = candidate_errors[inlier_mask]
    finite_candidate = candidate_errors[np.isfinite(candidate_errors)]
    finite_inliers = inlier_errors[np.isfinite(inlier_errors)]

    def stats(values: np.ndarray) -> Dict[str, float]:
        if values.size == 0:
            return {"median": 0.0, "p95": 0.0, "max": 0.0, "mean": 0.0}
        return {
            "median": round(float(np.median(values)), 6),
            "p95": round(float(np.percentile(values, 95)), 6),
            "max": round(float(np.max(values)), 6),
            "mean": round(float(np.mean(values)), 6),
        }

    histogram, edges = np.histogram(
        finite_inliers if finite_inliers.size else np.zeros((1,), dtype=np.float64),
        bins=np.linspace(0.0, max(config.ransac_threshold_px * 2.0, 1.0), 17),
    )
    record = {
        "homography": matrix_to_list(homography),
        "inlier_count": int(inlier_indices.size),
        "inlier_ratio": round(float(inlier_indices.size / max(1, len(matches))), 6),
        "inlier_indices": [int(v) for v in inlier_indices.tolist()],
        "candidate_reprojection_error": stats(finite_candidate),
        "inlier_reprojection_error": stats(finite_inliers),
        "reprojection_error_histogram": {
            "counts": [int(v) for v in histogram.tolist()],
            "edges": [round(float(v), 6) for v in edges.tolist()],
        },
    }
    return HomographyEstimate(
        homography=homography,
        inlier_mask=inlier_mask,
        inlier_indices=inlier_indices,
        candidate_errors=candidate_errors,
        inlier_errors=inlier_errors,
        record=record,
    )


def refine_homography_ecc(
    frame: np.ndarray,
    reference: np.ndarray,
    homography: np.ndarray,
    config: ProcessingConfig,
) -> Tuple[np.ndarray, Dict[str, object]]:
    """Refine the feature-based homography with direct grayscale alignment."""
    info: Dict[str, object] = {
        "enabled": bool(config.ecc_refinement),
        "used": False,
        "correlation": None,
        "reason": None,
    }
    if not config.ecc_refinement:
        return homography, info
    if homography.shape != (3, 3) or not np.all(np.isfinite(homography)):
        info["reason"] = "invalid initial homography"
        return homography, info
    template = cv2.GaussianBlur(
        reference.astype(np.float32), (config.ecc_gaussian_filter, config.ecc_gaussian_filter), 0
    )
    target = cv2.GaussianBlur(
        frame.astype(np.float32), (config.ecc_gaussian_filter, config.ecc_gaussian_filter), 0
    )
    inverse_initial = np.linalg.inv(homography).astype(np.float32)
    warp_inverse = np.eye(3, dtype=np.float32)
    warp_inverse[:2, :] = inverse_initial[:2, :]
    criteria = (
        cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT,
        int(config.ecc_iterations),
        float(config.ecc_epsilon),
    )
    try:
        correlation, warp_inverse = cv2.findTransformECC(
            template,
            target,
            warp_inverse,
            cv2.MOTION_HOMOGRAPHY,
            criteria,
            None,
            int(config.ecc_gaussian_filter),
        )
    except cv2.error as error:
        info["reason"] = str(error).splitlines()[-1]
        return homography, info
    if not np.all(np.isfinite(warp_inverse)) or abs(float(warp_inverse[2, 2])) < 1e-8:
        info["reason"] = "ECC produced a degenerate transform"
        return homography, info
    refined = np.linalg.inv(warp_inverse.astype(np.float64))
    refined /= refined[2, 2]
    corners = np.array(
        [[0.0, 0.0], [frame.shape[1] - 1.0, 0.0], [frame.shape[1] - 1.0, frame.shape[0] - 1.0], [0.0, frame.shape[0] - 1.0]]
    )
    initial_points = _apply_homography(homography, corners)
    refined_points = _apply_homography(refined, corners)
    movement = float(np.max(np.linalg.norm(initial_points - refined_points, axis=1)))
    info["correlation"] = round(float(correlation), 6)
    info["corner_movement_px"] = round(movement, 6)
    if correlation < config.ecc_min_correlation:
        info["reason"] = f"ECC correlation below threshold ({correlation:.4f})"
        return homography, info
    if movement > config.ecc_max_corner_movement_px:
        info["reason"] = f"ECC moved image corners too far ({movement:.3f}px)"
        return homography, info
    info["used"] = True
    return refined, info


def update_reprojection_record(
    record: Dict[str, object],
    homography: np.ndarray,
    matches: MatchSet,
    inlier_indices: np.ndarray,
    config: ProcessingConfig,
) -> Tuple[np.ndarray, np.ndarray]:
    errors = reprojection_errors(homography, matches.frame_points, matches.reference_points)
    inlier_errors = errors[inlier_indices]
    finite_candidate = errors[np.isfinite(errors)]
    finite_inliers = inlier_errors[np.isfinite(inlier_errors)]

    def stats(values: np.ndarray) -> Dict[str, float]:
        if values.size == 0:
            return {"median": 0.0, "p95": 0.0, "max": 0.0, "mean": 0.0}
        return {
            "median": round(float(np.median(values)), 6),
            "p95": round(float(np.percentile(values, 95)), 6),
            "max": round(float(np.max(values)), 6),
            "mean": round(float(np.mean(values)), 6),
        }

    histogram, edges = np.histogram(
        finite_inliers if finite_inliers.size else np.zeros((1,), dtype=np.float64),
        bins=np.linspace(0.0, max(config.ransac_threshold_px * 2.0, 1.0), 17),
    )
    record["homography"] = matrix_to_list(homography)
    record["candidate_reprojection_error"] = stats(finite_candidate)
    record["inlier_reprojection_error"] = stats(finite_inliers)
    record["reprojection_error_histogram"] = {
        "counts": [int(v) for v in histogram.tolist()],
        "edges": [round(float(v), 6) for v in edges.tolist()],
    }
    return errors, inlier_errors


def warp_to_reference(
    image: np.ndarray,
    homography: np.ndarray,
    shape: Tuple[int, int],
) -> Tuple[np.ndarray, np.ndarray]:
    height, width = shape
    warped = cv2.warpPerspective(
        image.astype(np.float32),
        homography.astype(np.float64),
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    mask = cv2.warpPerspective(
        np.ones(image.shape, dtype=np.float32),
        homography.astype(np.float64),
        (width, height),
        flags=cv2.INTER_NEAREST,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    return warped, mask > 0.5


def robust_affine_intensity(
    source: np.ndarray,
    target: np.ndarray,
    valid: np.ndarray,
) -> Tuple[float, float]:
    if np.count_nonzero(valid) < 32:
        return 1.0, 0.0
    source_values = np.clip(source[valid], 0.0, 1.0)
    target_values = np.clip(target[valid], 0.0, 1.0)
    source_p10, source_p90 = np.percentile(source_values, [10, 90])
    target_p10, target_p90 = np.percentile(target_values, [10, 90])
    span = float(source_p90 - source_p10)
    if span < 1e-5:
        gain = float(np.median(target_values) / max(np.median(source_values), 1e-5))
        gain = float(np.clip(gain, 0.35, 4.0))
        return gain, float(target_values.mean() - gain * source_values.mean())
    gain = float((target_p90 - target_p10) / span)
    gain = float(np.clip(gain, 0.25, 5.0))
    offset = float(target_p10 - gain * source_p10)
    return gain, float(np.clip(offset, -0.2, 0.2))


def robust_histogram_intensity(
    source: np.ndarray,
    target: np.ndarray,
    valid: np.ndarray,
) -> np.ndarray:
    """Match local exposure non-linearly while preserving the source geometry."""
    if np.count_nonzero(valid) < 64:
        return np.clip(source, 0.0, 1.0)
    source_values = np.clip(source[valid], 0.0, 1.0)
    target_values = np.clip(target[valid], 0.0, 1.0)
    percentiles = np.linspace(2.0, 98.0, 25)
    source_q = np.percentile(source_values, percentiles)
    target_q = np.percentile(target_values, percentiles)
    target_q = np.maximum.accumulate(target_q)
    unique_source, unique_indices = np.unique(source_q, return_index=True)
    if unique_source.size < 3:
        gain, offset = robust_affine_intensity(source, target, valid)
        return np.clip(source * gain + offset, 0.0, 1.0)
    mapped = np.interp(
        source,
        unique_source,
        target_q[unique_indices],
        left=float(target_q[0]),
        right=float(target_q[-1]),
    )
    return np.clip(mapped, 0.0, 1.0).astype(np.float32)


def normalized_alignment(
    frame: np.ndarray,
    reference: np.ndarray,
    homography: np.ndarray,
    shape: Tuple[int, int],
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, float, float]:
    raw_aligned, frame_valid = warp_to_reference(frame, homography, shape)
    reference_valid = np.ones(shape, dtype=bool)
    valid = frame_valid & reference_valid
    gain, offset = robust_affine_intensity(raw_aligned, reference, valid)
    normalized = robust_histogram_intensity(raw_aligned, reference, valid)
    return normalized, raw_aligned, valid, gain, offset


def overlap_residuals(
    aligned: np.ndarray,
    reference: np.ndarray,
    valid: np.ndarray,
    config: ProcessingConfig,
) -> Dict[str, object]:
    residual = np.zeros_like(reference, dtype=np.float32)
    residual[valid] = np.abs(aligned[valid] - reference[valid])
    values = residual[valid]
    if values.size == 0:
        return {
            "mean_abs": 0.0,
            "p95": 0.0,
            "p99": 0.0,
            "suspicious": True,
            "suspicious_bbox": None,
            "suspicious_regions": [],
            "overlap_pixels": 0,
        }

    high_mask = (residual > config.residual_suspicious_pixel_threshold) & valid
    count, labels, stats, _ = cv2.connectedComponentsWithStats(high_mask.astype(np.uint8), 8)
    regions: List[Dict[str, object]] = []
    if count > 1:
        for label in range(1, count):
            area = int(stats[label, cv2.CC_STAT_AREA])
            if area < config.residual_component_min_area:
                continue
            regions.append(
                {
                    "bbox": bbox_dict(
                        int(stats[label, cv2.CC_STAT_LEFT]),
                        int(stats[label, cv2.CC_STAT_TOP]),
                        int(stats[label, cv2.CC_STAT_WIDTH]),
                        int(stats[label, cv2.CC_STAT_HEIGHT]),
                    ),
                    "area": area,
                    "max_residual": round(float(residual[labels == label].max()), 6),
                }
            )
    regions.sort(key=lambda item: int(item["area"]), reverse=True)
    suspicious_bbox = bbox_from_mask(high_mask)
    mean_abs = float(values.mean())
    p95 = float(np.percentile(values, 95))
    suspicious = bool(
        mean_abs > config.residual_mean_threshold
        or p95 > config.residual_p95_threshold
    )
    return {
        "mean_abs": round(mean_abs, 6),
        "p95": round(p95, 6),
        "p99": round(float(np.percentile(values, 99)), 6),
        "suspicious": suspicious,
        "suspicious_bbox": suspicious_bbox,
        "suspicious_regions": regions[:8],
        "overlap_pixels": int(values.size),
        "overlap_fraction": round(float(values.size / max(1, valid.size)), 6),
        "high_residual_pixels": int(np.count_nonzero(high_mask)),
    }


def homography_truth_error(
    estimated: np.ndarray | None,
    truth: np.ndarray,
    width: int,
    height: int,
) -> Dict[str, float]:
    if estimated is None:
        return {"mean_corner_px": float("inf"), "max_corner_px": float("inf")}
    corners = np.array(
        [[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]],
        dtype=np.float64,
    )
    projection_estimated = _apply_homography(estimated, corners)
    projection_truth = _apply_homography(truth, corners)
    errors = np.linalg.norm(projection_estimated - projection_truth, axis=1)
    return {
        "mean_corner_px": round(float(errors.mean()), 6),
        "max_corner_px": round(float(errors.max()), 6),
        "corner_errors_px": [round(float(v), 6) for v in errors.tolist()],
    }
