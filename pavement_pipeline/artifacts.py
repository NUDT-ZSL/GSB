from __future__ import annotations

from typing import Any

import numpy as np

from .array_ops import bilinear_sample, boundary_mask, box_filter
from .config import PipelineConfig
from .sample import Sample


def _normal_field(value: np.ndarray, x: float, y: float) -> tuple[float, float]:
    height, width = value.shape
    x0 = max(0, min(width - 1, int(round(x)) - 2))
    x1 = min(width, int(round(x)) + 3)
    y0 = max(0, min(height - 1, int(round(y)) - 2))
    y1 = min(height, int(round(y)) + 3)
    patch = np.asarray(value[y0:y1, x0:x1], dtype=np.float64)
    gy, gx = np.gradient(patch)
    center_y = min(patch.shape[0] - 1, max(0, int(round(y)) - y0))
    center_x = min(patch.shape[1] - 1, max(0, int(round(x)) - x0))
    norm = float(np.sqrt(gx[center_y, center_x] ** 2 + gy[center_y, center_x] ** 2))
    if norm <= 1.0e-9:
        return 1.0, 0.0
    return float(gx[center_y, center_x] / norm), float(gy[center_y, center_x] / norm)


def _gradient_along_normal(
    image: np.ndarray,
    x: float,
    y: float,
    normal_x: float,
    normal_y: float,
    step: float = 1.15,
) -> float:
    plus = bilinear_sample(image, x + normal_x * step, y + normal_y * step)
    minus = bilinear_sample(image, x - normal_x * step, y - normal_y * step)
    return float(plus - minus)


def artifact_boundary_statistics(
    fused: np.ndarray,
    original_mosaic: np.ndarray,
    truth_mask: np.ndarray,
    sample: Sample,
    config: PipelineConfig,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    boundary = boundary_mask(truth_mask)
    smoothed = box_filter(truth_mask.astype(np.float64), 5)
    ys, xs = np.nonzero(boundary)
    rows: list[dict[str, Any]] = []
    for y, x in zip(ys.tolist(), xs.tolist()):
        normal_x, normal_y = _normal_field(smoothed, float(x), float(y))
        fused_gradient = _gradient_along_normal(fused, float(x), float(y), normal_x, normal_y)
        original_gradient = _gradient_along_normal(
            original_mosaic, float(x), float(y), normal_x, normal_y
        )
        difference = fused_gradient - original_gradient
        block = sample.block_at_x(int(x))
        rows.append(
            {
                "boundary_id": len(rows) + 1,
                "x": int(x),
                "y": int(y),
                "segment_id": block["segment_id"] if block else "",
                "block_id": int(block["block_id"]) if block else -1,
                "normal_x": normal_x,
                "normal_y": normal_y,
                "fused_gradient": fused_gradient,
                "original_gradient": original_gradient,
                "gradient_difference": difference,
                "absolute_difference": abs(difference),
                "exceeds_threshold": abs(difference) > float(config.artifact_threshold),
            }
        )
    rows.sort(key=lambda item: (-item["absolute_difference"], item["y"], item["x"]))
    for index, row in enumerate(rows):
        row["boundary_id"] = index + 1

    differences = np.asarray([row["gradient_difference"] for row in rows], dtype=np.float64)
    absolute = np.abs(differences)
    if differences.size:
        stats = {
            "boundary_point_count": int(differences.size),
            "outlier_count": int(np.count_nonzero(absolute > float(config.artifact_threshold))),
            "outlier_ratio": float(np.count_nonzero(absolute > float(config.artifact_threshold)) / differences.size),
            "difference_mean": float(differences.mean()),
            "difference_std": float(differences.std(ddof=0)),
            "difference_p50": float(np.percentile(differences, 50)),
            "difference_p90": float(np.percentile(differences, 90)),
            "difference_p95": float(np.percentile(differences, 95)),
            "difference_p99": float(np.percentile(differences, 99)),
            "difference_min": float(differences.min()),
            "difference_max": float(differences.max()),
            "absolute_mean": float(absolute.mean()),
            "absolute_std": float(absolute.std(ddof=0)),
            "absolute_p50": float(np.percentile(absolute, 50)),
            "absolute_p90": float(np.percentile(absolute, 90)),
            "absolute_p95": float(np.percentile(absolute, 95)),
            "absolute_p99": float(np.percentile(absolute, 99)),
            "absolute_max": float(absolute.max()),
            "threshold": float(config.artifact_threshold),
        }
    else:
        stats = {
            "boundary_point_count": 0,
            "outlier_count": 0,
            "outlier_ratio": 0.0,
            "difference_mean": 0.0,
            "difference_std": 0.0,
            "difference_p50": 0.0,
            "difference_p90": 0.0,
            "difference_p95": 0.0,
            "difference_p99": 0.0,
            "difference_min": 0.0,
            "difference_max": 0.0,
            "absolute_mean": 0.0,
            "absolute_std": 0.0,
            "absolute_p50": 0.0,
            "absolute_p90": 0.0,
            "absolute_p95": 0.0,
            "absolute_p99": 0.0,
            "absolute_max": 0.0,
            "threshold": float(config.artifact_threshold),
        }
    return rows, stats
