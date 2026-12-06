from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

import cv2
import numpy as np

from .config import ProcessingConfig
from .io_utils import bbox_dict


@dataclass
class FrameImage:
    frame_id: str
    aligned: np.ndarray
    raw_aligned: np.ndarray
    valid: np.ndarray
    base_weight: np.ndarray
    eligible: bool
    exposure_prior: float = 1.0


def _tile_histogram_score(
    image: np.ndarray,
    valid: np.ndarray,
    config: ProcessingConfig,
) -> np.ndarray:
    """Score local exposure from a small histogram in each tile."""
    height, width = image.shape
    tile = max(8, int(config.exposure_tile))
    rows = int(np.ceil(height / tile))
    cols = int(np.ceil(width / tile))
    tile_scores = np.zeros((rows, cols), dtype=np.float32)
    bins = 16
    for row in range(rows):
        for col in range(cols):
            y0, y1 = row * tile, min(height, (row + 1) * tile)
            x0, x1 = col * tile, min(width, (col + 1) * tile)
            values = image[y0:y1, x0:x1][valid[y0:y1, x0:x1]]
            if values.size < 4:
                tile_scores[row, col] = 0.0
                continue
            histogram, edges = np.histogram(values, bins=bins, range=(0.0, 1.0), density=False)
            probabilities = histogram.astype(np.float64) / max(1.0, float(histogram.sum()))
            entropy = -float(np.sum(probabilities * np.log(probabilities + 1e-12))) / np.log(bins)
            mean_value = float(values.mean())
            high_clip = float(np.mean(values >= 0.985))
            low_clip = float(np.mean(values <= 0.004))
            p10, p90 = np.percentile(values, [10, 90])
            dynamic_range = float(p90 - p10)

            mean_term = float(
                np.exp(-0.5 * ((mean_value - config.exposure_target) / config.exposure_width) ** 2)
            )
            clip_term = max(0.02, (1.0 - high_clip) ** 2) * (1.0 - 0.55 * low_clip)
            range_term = 0.55 + 0.45 * float(np.clip(dynamic_range / 0.28, 0.0, 1.0))
            entropy_term = 0.55 + 0.45 * float(np.clip(entropy, 0.0, 1.0))
            tile_scores[row, col] = np.clip(
                mean_term * clip_term * range_term * entropy_term,
                0.0,
                1.0,
            )
    score = cv2.resize(tile_scores, (width, height), interpolation=cv2.INTER_LINEAR)
    return np.clip(score, 0.0, 1.0).astype(np.float32)


def _sharpness_score(
    image: np.ndarray,
    config: ProcessingConfig,
) -> Tuple[np.ndarray, np.ndarray]:
    smoothed = cv2.GaussianBlur(
        image.astype(np.float32),
        (0, 0),
        sigmaX=float(config.sharpness_sigma),
        sigmaY=float(config.sharpness_sigma),
    )
    laplacian = cv2.Laplacian(smoothed, cv2.CV_32F, ksize=3)
    absolute = np.abs(laplacian)
    response = cv2.GaussianBlur(absolute, (0, 0), 1.0)
    score = np.clip(
        (response / max(config.sharpness_scale, 1e-6)).astype(np.float32),
        0.0,
        1.0,
    )
    return score, laplacian


def compute_frame_weight(
    frame: FrameImage,
    config: ProcessingConfig,
) -> Tuple[np.ndarray, Dict[str, object]]:
    if not frame.eligible:
        empty = np.zeros(frame.aligned.shape, dtype=np.float32)
        return empty, {
            "exposure_score_mean": 0.0,
            "sharpness_score_mean": 0.0,
            "eligible": False,
        }
    exposure_score = _tile_histogram_score(frame.raw_aligned, frame.valid, config)
    sharpness_score, laplacian = _sharpness_score(frame.aligned, config)
    combined = np.power(np.maximum(exposure_score, 1e-6), config.exposure_alpha) * np.power(
        np.maximum(sharpness_score, 1e-6), config.sharpness_beta
    )
    combined *= float(np.clip(frame.exposure_prior, 0.05, 1.0))
    base = np.where(frame.valid, combined + config.weight_floor, 0.0).astype(np.float32)
    base[~frame.valid] = 0.0
    summary = {
        "exposure_score_mean": round(float(exposure_score[frame.valid].mean()), 6)
        if np.any(frame.valid) else 0.0,
        "exposure_score_p10": round(float(np.percentile(exposure_score[frame.valid], 10)), 6)
        if np.any(frame.valid) else 0.0,
        "sharpness_score_mean": round(float(sharpness_score[frame.valid].mean()), 6)
        if np.any(frame.valid) else 0.0,
        "laplacian_response_p90": round(float(np.percentile(np.abs(laplacian[frame.valid]), 90)), 6)
        if np.any(frame.valid) else 0.0,
        "exposure_parameter_prior": round(float(frame.exposure_prior), 6),
        "eligible": True,
    }
    return base, summary


def restore_cached_base_weights(
    frame: FrameImage,
    cached_base: np.ndarray,
    config: ProcessingConfig,
) -> np.ndarray:
    cached = np.asarray(cached_base, dtype=np.float32)
    if cached.shape != frame.aligned.shape:
        raise ValueError("Cached base weight shape does not match frame")
    cached[~frame.valid] = 0.0
    if not frame.eligible:
        cached[:] = 0.0
    return cached


def normalize_weights(
    frames: Sequence[FrameImage],
    base_weights: Sequence[np.ndarray],
) -> Tuple[np.ndarray, np.ndarray]:
    if not frames:
        raise ValueError("At least one frame is required")
    height, width = frames[0].aligned.shape
    stack = np.stack(
        [np.where(frame.valid, base, 0.0).astype(np.float32) for frame, base in zip(frames, base_weights)],
        axis=0,
    )
    denominator = stack.sum(axis=0, dtype=np.float32)
    weights = np.zeros_like(stack, dtype=np.float32)
    populated = denominator > 0
    weights[:, populated] = stack[:, populated] / denominator[populated][None, :]
    return weights, denominator


def fuse_frames(
    frames: Sequence[FrameImage],
    weights: np.ndarray,
    config: ProcessingConfig,
) -> Dict[str, object]:
    if not frames:
        raise ValueError("At least one frame is required")
    valid_stack = np.stack([frame.valid for frame in frames], axis=0)
    image_stack = np.stack([frame.aligned for frame in frames], axis=0)
    sum_weights = weights.sum(axis=0, dtype=np.float32)
    denominator = np.where(sum_weights > 0, sum_weights, 1.0)
    fused = np.sum(weights * image_stack, axis=0, dtype=np.float32) / denominator
    fused = np.clip(fused, 0.0, 1.0).astype(np.float32)

    squared = np.sum(weights * weights, axis=0, dtype=np.float32)
    effective_count = np.where(squared > 0, 1.0 / np.maximum(squared, 1e-12), 0.0)
    maximum_count = np.maximum(valid_stack.sum(axis=0, dtype=np.float32), 1.0)
    dispersion = np.clip(1.0 - effective_count / maximum_count, 0.0, 1.0).astype(np.float32)

    masked = np.where(valid_stack, image_stack, np.nan)
    consensus = np.nanmedian(masked, axis=0)
    consensus = np.where(np.isfinite(consensus), consensus, fused)
    disagreement = np.sum(
        weights * np.abs(image_stack - consensus[None, :, :]), axis=0, dtype=np.float32
    ) / denominator
    outlier = (np.abs(image_stack - consensus[None, :, :]) > config.ghost_diff_threshold) & valid_stack
    conflict_weight = np.sum(weights * outlier.astype(np.float32), axis=0)
    disagreement_norm = np.clip(
        (disagreement - config.ghost_diff_threshold)
        / max(config.ghost_diff_threshold * 2.5, 1e-6),
        0.0,
        1.0,
    )
    dispersion_norm = dispersion
    conflict_norm = np.clip(conflict_weight * 2.5, 0.0, 1.0)
    ghost_confidence = (
        disagreement_norm * (0.35 + 0.65 * dispersion_norm) * (0.15 + 0.85 * conflict_norm)
    ).astype(np.float32)
    ghost_confidence = np.clip(ghost_confidence, 0.0, 1.0)
    ghost_mask = ghost_confidence >= config.ghost_confidence_threshold
    ghost_mask = np.where(fused < 0.90, ghost_mask, False)

    kernel = np.ones((3, 3), dtype=np.uint8)
    closed = cv2.morphologyEx(
        ghost_mask.astype(np.uint8),
        cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)),
    )
    opened = cv2.morphologyEx(closed, cv2.MORPH_OPEN, kernel)
    if config.ghost_dilate > 0:
        opened = cv2.dilate(
            opened,
            np.ones((config.ghost_dilate * 2 + 1, config.ghost_dilate * 2 + 1), dtype=np.uint8),
        )
    component_count, labels, stats, centroids = cv2.connectedComponentsWithStats(opened, 8)
    alerts: List[Dict[str, object]] = []
    for label in range(1, component_count):
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area < config.ghost_min_area:
            continue
        component = labels == label
        involved: List[str] = []
        for frame, outlier_map in zip(frames, outlier):
            overlap = int(np.count_nonzero(component & outlier_map))
            if overlap >= max(3, int(area * 0.08)):
                involved.append(frame.frame_id)
        if not involved:
            best_index = int(np.argmax(weights[:, component].mean(axis=1)))
            involved = [frames[best_index].frame_id]
        alerts.append(
            {
                "id": f"G{len(alerts) + 1:03d}",
                "bbox": bbox_dict(
                    int(stats[label, cv2.CC_STAT_LEFT]),
                    int(stats[label, cv2.CC_STAT_TOP]),
                    int(stats[label, cv2.CC_STAT_WIDTH]),
                    int(stats[label, cv2.CC_STAT_HEIGHT]),
                ),
                "area": area,
                "centroid": [round(float(centroids[label, 0]), 3), round(float(centroids[label, 1]), 3)],
                "frame_ids": involved,
                "mean_confidence": round(float(ghost_confidence[component].mean()), 6),
                "max_confidence": round(float(ghost_confidence[component].max()), 6),
                "mean_weight_dispersion": round(float(dispersion[component].mean()), 6),
                "mean_effective_frames": round(float(effective_count[component].mean()), 6),
                "cause_hint": "aligned temporal disagreement with complementary frame weights",
            }
        )
    alerts.sort(key=lambda item: int(item["area"]), reverse=True)

    contributions = []
    total_contribution = float(weights.sum())
    for index, frame in enumerate(frames):
        frame_sum = float(weights[index].sum())
        contributions.append(
            {
                "frame_id": frame.frame_id,
                "weight_sum": round(frame_sum, 6),
                "weight_share": round(frame_sum / max(total_contribution, 1e-12), 6),
                "effective_pixels": int(np.count_nonzero(weights[index] > 0)),
                "strong_pixels": int(
                    np.count_nonzero(weights[index] >= 1.0 / max(1, len(frames) * 2.0))
                ),
                "mean_normalized_weight": round(
                    float(weights[index].sum() / max(1, np.count_nonzero(valid_stack[index]))), 6
                ),
            }
        )
    return {
        "fused": fused,
        "effective_count": effective_count.astype(np.float32),
        "weight_dispersion": dispersion,
        "ghost_confidence": ghost_confidence,
        "ghost_mask": opened.astype(bool),
        "ghost_alerts": alerts,
        "contributions": contributions,
        "valid_pixel_union": int(np.count_nonzero(np.any(valid_stack, axis=0))),
        "unnormalized_pixels": int(np.count_nonzero((sum_weights <= 0) & np.any(valid_stack, axis=0))),
    }
