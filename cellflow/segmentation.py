from __future__ import annotations

from typing import Any

import numpy as np

from .config import SegmentationConfig
from .features import build_appearance_descriptor, classify_cell
from .geometry import chamfer_distance, label_components, marker_watershed
from .imaging import (
    gaussian_blur_float,
    morphological_closing,
    morphological_opening,
    normalize_channel,
    otsu_threshold,
)
from .models import Instance


def _bbox(mask: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.where(mask)
    if ys.size == 0:
        return 0, 0, mask.shape[1], mask.shape[0]
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _circularity(mask: np.ndarray) -> tuple[float, int]:
    area = int(mask.sum())
    padded = np.pad(mask, pad_width=1, constant_values=False)
    exposed_edges = (
        int(np.count_nonzero(mask & ~padded[1:-1, 2:]))
        + int(np.count_nonzero(mask & ~padded[1:-1, :-2]))
        + int(np.count_nonzero(mask & ~padded[2:, 1:-1]))
        + int(np.count_nonzero(mask & ~padded[:-2, 1:-1]))
    )
    perimeter = exposed_edges
    if perimeter == 0:
        return 0.0, perimeter
    return float(4.0 * np.pi * area / (perimeter * perimeter)), perimeter


def _confidence(
    mask: np.ndarray,
    evidence: np.ndarray,
    threshold: float,
    class_scores: dict[str, float],
    seed_count: int,
    area: int,
) -> float:
    channel_margin = float(np.clip((evidence[mask].mean() - threshold) / 0.28, 0, 1))
    shape_score = float(
        np.clip(
            class_scores["round_suspension"] * 0.5
            + min(area / 180.0, 1.0) * 0.5,
            0,
            1,
        )
    )
    separation_score = 0.82 if seed_count == 1 else min(0.96, 0.72 + 0.08 * seed_count)
    score = (
        0.30 * class_scores["classification_confidence"]
        + 0.25 * channel_margin
        + 0.20 * shape_score
        + 0.15 * separation_score
        + 0.10 * min(area / 120.0, 1.0)
    )
    return round(float(np.clip(score, 0.05, 0.995)), 3)


def segment_frame(
    bright: np.ndarray,
    fluorescence: np.ndarray,
    frame_index: int,
    config: SegmentationConfig | None = None,
) -> list[Instance]:
    config = config or SegmentationConfig()
    if bright.shape != fluorescence.shape:
        raise ValueError("bright and fluorescence frames must have the same shape")
    height, width = bright.shape
    bright_norm = normalize_channel(bright)
    fluor_norm = normalize_channel(fluorescence)

    bright_background = gaussian_blur_float(bright_norm, config.background_sigma)
    fluor_background = gaussian_blur_float(fluor_norm, config.background_sigma)
    bright_contrast = np.clip(bright_background - bright_norm, 0.0, 1.0)
    fluor_contrast = np.clip(fluor_norm - fluor_background, 0.0, 1.0)

    combined = 0.52 * bright_contrast + 0.48 * fluor_contrast
    evidence = gaussian_blur_float(combined, config.smooth_sigma)
    evidence = np.clip(evidence, 0.0, 1.0)

    otsu_value = otsu_threshold(evidence)
    threshold = max(
        config.evidence_floor,
        otsu_value * config.threshold_scale + config.otsu_bias,
    )
    binary = evidence >= threshold
    binary = morphological_opening(binary, config.opening_size)
    binary = morphological_closing(binary, config.opening_size)

    component_labels, component_count = label_components(binary)
    instances: list[Instance] = []
    for component_id in range(1, component_count + 1):
        component_mask = component_labels == component_id
        component_area = int(component_mask.sum())
        if component_area < config.component_min_area:
            continue

        distance = chamfer_distance(component_mask)
        region_labels, seed_count = marker_watershed(component_mask, distance, config)
        region_ids = [int(value) for value in np.unique(region_labels) if value != 0]
        for region_id in region_ids:
            mask = region_labels == region_id
            area = int(mask.sum())
            if area < config.min_area:
                continue

            ys, xs = np.where(mask)
            centroid_x = float(xs.mean())
            centroid_y = float(ys.mean())
            bbox = _bbox(mask)
            circularity, perimeter = _circularity(mask)
            mean_bright = float(bright_norm[mask].mean())
            mean_fluor = float(fluor_norm[mask].mean())
            mean_bf_contrast = float(bright_contrast[mask].mean())
            mean_fl_contrast = float(fluor_contrast[mask].mean())
            class_label, class_scores, class_confidence = classify_cell(
                area,
                circularity,
                mean_bf_contrast,
                mean_fl_contrast,
            )
            descriptor = build_appearance_descriptor(
                mask,
                bright_contrast,
                fluor_contrast,
                circularity,
                area,
                mean_bf_contrast,
                mean_fl_contrast,
            )
            confidence = _confidence(
                mask, evidence, threshold, class_scores, seed_count, area
            )
            basis: dict[str, Any] = {
                "background_estimation": {
                    "method": "gaussian_blur",
                    "sigma_pixels": config.background_sigma,
                    "bright_background_mean": round(float(bright_background[mask].mean()), 4),
                    "fluorescence_background_mean": round(float(fluor_background[mask].mean()), 4),
                },
                "threshold_segmentation": {
                    "method": "otsu_on_combined_contrast",
                    "otsu_value": round(float(otsu_value), 4),
                    "applied_threshold": round(float(threshold), 4),
                    "bright_weight": 0.52,
                    "fluorescence_weight": 0.48,
                },
                "separation": {
                    "method": "chamfer_distance_transform_then_marker_watershed",
                    "component_id": component_id,
                    "watershed_seed_count": int(seed_count),
                    "distance_peak": round(float(distance[mask].max()), 2),
                    "morphology": "3x3 opening then closing",
                },
                "classification_rules": class_scores,
                "shape": {
                    "area_pixels": area,
                    "perimeter_pixels": perimeter,
                    "circularity": round(circularity, 4),
                    "mean_brightfield_normalized": round(mean_bright, 4),
                    "mean_fluorescence_normalized": round(mean_fluor, 4),
                    "mean_bright_contrast": round(mean_bf_contrast, 4),
                    "mean_fluorescence_contrast": round(mean_fl_contrast, 4),
                },
                "confidence_inputs": {
                    "classification_confidence": class_confidence,
                    "threshold_margin": round(
                        float(np.clip((evidence[mask].mean() - threshold) / 0.28, 0, 1)), 4
                    ),
                },
            }
            features = {
                "area": float(area),
                "circularity": round(circularity, 6),
                "perimeter": float(perimeter),
                "mean_brightfield": mean_bright,
                "mean_fluorescence": mean_fluor,
                "mean_bright_contrast": mean_bf_contrast,
                "mean_fluorescence_contrast": mean_fl_contrast,
                "class_confidence": class_confidence,
                "watershed_seed_count": float(seed_count),
            }
            instances.append(
                Instance(
                    frame=frame_index,
                    index=-1,
                    mask=mask,
                    bbox=bbox,
                    centroid=(centroid_x, centroid_y),
                    area=area,
                    circularity=circularity,
                    class_label=class_label,
                    confidence=confidence,
                    basis=basis,
                    features=features,
                    descriptor=descriptor,
                )
            )

    instances.sort(key=lambda item: (item.centroid_y, item.centroid_x, item.area))
    for index, instance in enumerate(instances):
        instance.index = index
    return instances


def segment_all_frames(
    bright_frames: list[np.ndarray],
    fluor_frames: list[np.ndarray],
    config: SegmentationConfig | None = None,
) -> dict[int, list[Instance]]:
    result: dict[int, list[Instance]] = {}
    for frame_index, (bright, fluor) in enumerate(zip(bright_frames, fluor_frames)):
        result[frame_index] = segment_frame(bright, fluor, frame_index, config)
    return result
