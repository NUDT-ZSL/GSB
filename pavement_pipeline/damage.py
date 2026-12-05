from __future__ import annotations

from typing import Any

import numpy as np

from .array_ops import box_filter, binary_dilate, filter_components
from .config import PipelineConfig
from .sample import Sample


def detect_damage(
    image: np.ndarray,
    config: PipelineConfig,
    sample: Sample,
) -> tuple[np.ndarray, list[dict[str, Any]], dict[str, float]]:
    values = np.asarray(image, dtype=np.float64)
    background = box_filter(values, max(3, int(config.detection_window)))
    response = np.maximum(background - values, 0.0)
    median = float(np.median(response))
    mad = float(np.median(np.abs(response - median)))
    robust_threshold = median + float(config.detection_contrast_sigma) * 1.4826 * mad
    threshold = max(float(config.detection_threshold), robust_threshold)

    mask = response > threshold
    filtered, components = filter_components(mask, int(config.min_damage_area))
    if config.mask_dilation > 0:
        filtered = binary_dilate(filtered, int(config.mask_dilation))

    suspected: list[dict[str, Any]] = []
    for component in components:
        x0, y0, x1, y1 = (
            component["x0"],
            component["y0"],
            component["x1"],
            component["y1"],
        )
        center_x = int(round(component["centroid_x"]))
        block = sample.block_at_x(center_x)
        region_response = response[y0:y1, x0:x1].copy()
        suspected.append(
            {
                "suspected_id": len(suspected) + 1,
                "segment_id": block["segment_id"] if block else "",
                "block_id": int(block["block_id"]) if block else -1,
                "x0": int(x0),
                "y0": int(y0),
                "x1": int(x1),
                "y1": int(y1),
                "width": int(component["width"]),
                "height": int(component["height"]),
                "area": int(component["area"]),
                "centroid_x": float(component["centroid_x"]),
                "centroid_y": float(component["centroid_y"]),
                "peak_response": float(region_response.max()),
                "mean_response": float(region_response.mean()),
            }
        )
    stats = {
        "detection_threshold": float(threshold),
        "detection_threshold_floor": float(config.detection_threshold),
        "detection_threshold_robust": float(robust_threshold),
        "response_median": median,
        "response_mad": mad,
        "raw_candidate_pixels": int(mask.sum()),
        "detected_pixels": int(filtered.sum()),
        "detected_components": int(len(suspected)),
    }
    return filtered, suspected, stats
