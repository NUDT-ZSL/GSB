"""Normal-direction contour deviation against generator truth."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import BusinessError, E_CONTOUR_MEASUREMENT_FAILED
from .imaging import bilinear_sample, gradient_magnitude, percentile_or_nan


@dataclass
class ContourResult:
    summary: dict[str, Any]
    outliers: list[dict[str, Any]]


def _contour_normals(points: np.ndarray) -> np.ndarray:
    tangent = np.empty_like(points)
    tangent[1:-1] = points[2:] - points[:-2]
    tangent[0] = points[1] - points[0]
    tangent[-1] = points[-1] - points[-2]
    norm = np.maximum(np.hypot(tangent[:, 0], tangent[:, 1]), 1e-9)
    return np.column_stack((-tangent[:, 1] / norm, tangent[:, 0] / norm))


def _object_deviation(
    gradient: np.ndarray,
    points: np.ndarray,
    search_radius: float,
    config: dict[str, Any],
    gradient_threshold: float,
) -> np.ndarray:
    normals = _contour_normals(points)
    offsets = np.arange(
        -float(search_radius),
        float(search_radius) + 0.001,
        float(config.get("normal_search_step_px", 0.25)),
    )
    values = np.empty((len(points), len(offsets)), dtype=np.float64)
    for index in range(len(offsets)):
        x = points[:, 0] + normals[:, 0] * offsets[index]
        y = points[:, 1] + normals[:, 1] * offsets[index]
        values[:, index] = bilinear_sample(gradient, x, y)

    peak_index = np.argmax(values, axis=1)
    peak_value = values[np.arange(len(points)), peak_index]
    deviation = np.full(len(points), np.nan, dtype=np.float64)
    valid = peak_value >= gradient_threshold
    for index in np.nonzero(valid)[0]:
        selected = int(peak_index[index])
        if 0 < selected < len(offsets) - 1:
            left = values[index, selected - 1]
            center = values[index, selected]
            right = values[index, selected + 1]
            denominator = left - 2.0 * center + right
            if abs(denominator) > 1e-12:
                subpixel = 0.5 * (left - right) / denominator
                subpixel = float(np.clip(subpixel, -0.5, 0.5))
            else:
                subpixel = 0.0
            offset = offsets[selected] + subpixel * (
                offsets[1] - offsets[0]
            )
        else:
            offset = offsets[selected]
        deviation[index] = abs(float(offset))
    return deviation


def _distribution(values: np.ndarray) -> dict[str, Any]:
    finite = np.asarray(values, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        return {
            "count": 0,
            "mean_px": None,
            "median_px": None,
            "p95_px": None,
            "max_px": None,
            "rms_px": None,
        }
    return {
        "count": int(finite.size),
        "mean_px": float(np.mean(finite)),
        "median_px": float(np.median(finite)),
        "p95_px": float(np.percentile(finite, 95.0)),
        "max_px": float(np.max(finite)),
        "rms_px": float(np.sqrt(np.mean(finite**2))),
    }


def measure_contour_deviations(
    image: np.ndarray,
    truth_contours: list[dict[str, Any]],
    config: dict[str, Any],
) -> ContourResult:
    gradient = gradient_magnitude(np.asarray(image, dtype=np.float64))
    positive = gradient[np.isfinite(gradient)]
    if positive.size == 0:
        raise BusinessError(
            E_CONTOUR_MEASUREMENT_FAILED, "Gradient field is empty."
        )
    threshold = max(
        float(config.get("minimum_edge_gradient", 0.008)),
        float(np.percentile(positive, 70.0))
        * float(config.get("edge_gradient_percentile_scale", 0.45)),
    )
    point_limit = float(config.get("point_deviation_limit_px", 1.8))
    object_limit = float(config.get("object_p95_deviation_limit_px", 1.4))
    objects: list[dict[str, Any]] = []
    outliers: list[dict[str, Any]] = []
    category_values: dict[str, list[np.ndarray]] = {
        "solder_ball": [],
        "bond_wire": [],
    }
    category_object_outliers: dict[str, int] = {
        "solder_ball": 0,
        "bond_wire": 0,
    }
    category_point_outliers: dict[str, int] = {
        "solder_ball": 0,
        "bond_wire": 0,
    }
    for contour in truth_contours:
        category = str(contour["category"])
        points = np.asarray(contour["points"], dtype=np.float64)
        search_radius = float(config.get("normal_search_radius_px", 2.5))
        point_selection = np.ones(len(points), dtype=bool)
        if category == "bond_wire":
            wire_width = float(contour.get("width", 2.5))
            search_radius = min(
                search_radius, max(0.8, 0.40 * wire_width)
            )
            half = len(points) // 2
            if half >= 20:
                endpoint_margin = int(
                    config.get("wire_endpoint_margin_points", 6)
                )
                point_selection[:endpoint_margin] = False
                point_selection[half - endpoint_margin : half] = False
                point_selection[half : half + endpoint_margin] = False
                point_selection[-endpoint_margin:] = False
        deviations = _object_deviation(
            gradient, points, search_radius, config, threshold
        )
        deviations = np.where(point_selection, deviations, np.nan)
        finite = deviations[np.isfinite(deviations)]
        distribution = _distribution(deviations)
        point_outliers = int(np.count_nonzero(finite > point_limit))
        object_outlier = bool(
            finite.size == 0
            or distribution["p95_px"] > object_limit
        )
        object_metrics = {
            "id": contour["id"],
            "category": category,
            "point_count": int(len(points)),
            "measured_point_count": int(finite.size),
            "measurement_coverage": float(finite.size / max(len(points), 1)),
            "deviation": distribution,
            "point_outlier_count": point_outliers,
            "point_outlier_limit_px": point_limit,
            "object_outlier": object_outlier,
            "object_p95_limit_px": object_limit,
        }
        objects.append(object_metrics)
        category_values.setdefault(category, []).append(finite)
        if point_outliers:
            category_point_outliers[category] = (
                category_point_outliers.get(category, 0) + point_outliers
            )
        if object_outlier:
            category_object_outliers[category] = (
                category_object_outliers.get(category, 0) + 1
            )
            outlier_entry = dict(object_metrics)
            outlier_entry["reason"] = (
                "insufficient_edge_support"
                if finite.size == 0
                else "object_p95_exceeds_limit"
            )
            outliers.append(outlier_entry)

    categories: dict[str, Any] = {}
    for category, arrays in category_values.items():
        merged = (
            np.concatenate(arrays)
            if arrays
            else np.asarray([], dtype=np.float64)
        )
        categories[category] = {
            "distribution": _distribution(merged),
            "object_count": int(
                sum(1 for item in objects if item["category"] == category)
            ),
            "object_outlier_count": int(
                category_object_outliers.get(category, 0)
            ),
            "point_outlier_count": int(category_point_outliers.get(category, 0)),
        }
    coverage = (
        float(
            np.mean(
                [
                    item["measurement_coverage"]
                    for item in objects
                    if item["measured_point_count"] > 0
                ]
            )
        )
        if objects
        else 0.0
    )
    min_coverage = float(config.get("minimum_contour_coverage", 0.75))
    summary = {
        "edge_gradient_threshold": threshold,
        "objects": objects,
        "categories": categories,
        "outliers": outliers,
        "outlier_structure_count": len(outliers),
        "mean_measurement_coverage": coverage,
        "minimum_measurement_coverage": min_coverage,
        "coverage_pass": bool(coverage >= min_coverage),
        "deviation_pass": bool(len(outliers) == 0),
        "pass": bool(coverage >= min_coverage and len(outliers) == 0),
    }
    return ContourResult(summary=summary, outliers=outliers)

