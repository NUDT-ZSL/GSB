from __future__ import annotations

from typing import Any

import numpy as np

from .config import AnalysisConfig
from .gradient import histogram_bimodality, otsu_threshold
from .morphology import (
    binary_closing,
    binary_opening,
    connected_components,
    moving_average,
    oriented_polygon,
)


def _empty_result(
    diagnostics: dict[str, Any] | None = None,
) -> tuple[np.ndarray, list[tuple[int, int]], float, float, np.ndarray, dict[str, Any]]:
    diagnostics = diagnostics or {}
    return (
        np.zeros((0, 0), dtype=np.bool_),
        [],
        0.0,
        0.0,
        np.zeros(0, dtype=np.float32),
        diagnostics,
    )


def detect_shadow_band(
    corrected_mk: np.ndarray,
    config: AnalysisConfig,
    *,
    power_low: bool,
) -> tuple[np.ndarray, list[tuple[int, int]], float, float, np.ndarray, dict[str, Any]]:
    """Detect and geometrically regularize an array-shadow band.

    The low-power cue gates the interpretation, while the thermal histogram
    supplies the contrast. A smoothed projection profile along the band-thickness
    direction fixes the boundary so isolated thermal gradients cannot extend the
    subtraction region.
    """

    temperature_c = np.asarray(corrected_mk, dtype=np.float64) / 1000.0
    height, width = temperature_c.shape
    contrast = float(np.percentile(temperature_c, 99.0) - np.percentile(temperature_c, 1.0))
    if contrast < float(config.shadow_min_contrast_c) or not np.all(np.isfinite(temperature_c)):
        return _empty_result({"reason": "contrast-too-low", "contrast_c": contrast, "power_low": power_low})

    threshold = otsu_threshold(temperature_c)
    low_mask = temperature_c <= threshold
    low_fraction = float(low_mask.mean())
    high_values = temperature_c[~low_mask]
    low_values = temperature_c[low_mask]
    if high_values.size == 0 or low_values.size == 0:
        return _empty_result({"reason": "one-histogram-class", "power_low": power_low})
    separation = float(high_values.mean() - low_values.mean())
    bimodality = histogram_bimodality(temperature_c)
    if (
        separation < float(config.shadow_min_contrast_c)
        or low_fraction < float(config.shadow_min_low_fraction)
        or low_fraction > float(config.shadow_max_low_fraction)
    ):
        return _empty_result(
            {
                "reason": "not-bimodal",
                "contrast_c": contrast,
                "separation_c": separation,
                "low_fraction": low_fraction,
                "power_low": power_low,
                **bimodality,
            }
        )

    low_clean = binary_opening(binary_closing(low_mask, 3), 3)
    components = connected_components(low_clean)
    if not components:
        return _empty_result({"reason": "no-low-component", "power_low": power_low})
    largest = components[0]
    if len(largest) < max(4, int(config.min_region_pixels)):
        return _empty_result({"reason": "low-component-too-small", "power_low": power_low})

    ys = largest[:, 0]
    xs = largest[:, 1]
    xx = xs.astype(np.float64) * 2.0 / max(width - 1, 1) - 1.0
    yy = ys.astype(np.float64) * 2.0 / max(height - 1, 1) - 1.0
    centroid = (float(xx.mean()), float(yy.mean()))
    covariance = np.cov(np.stack([xx - centroid[0], yy - centroid[1]]))
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    major_axis = eigenvectors[:, int(np.argmax(eigenvalues))]
    if abs(major_axis[0]) + abs(major_axis[1]) < 1.0e-9:
        return _empty_result({"reason": "degenerate-orientation", "power_low": power_low})
    angle = float(np.arctan2(major_axis[1], major_axis[0]))
    normal = np.asarray([-major_axis[1], major_axis[0]], dtype=np.float64)

    grid_x = np.linspace(-1.0, 1.0, width)
    grid_y = np.linspace(-1.0, 1.0, height)
    gxx, gyy = np.meshgrid(grid_x, grid_y)
    across = normal[0] * (gxx - centroid[0]) + normal[1] * (gyy - centroid[1])
    candidate_across = normal[0] * (xx - centroid[0]) + normal[1] * (yy - centroid[1])

    bin_count = 72
    edges = np.linspace(float(across.min()), float(across.max()), bin_count + 1)
    flat_across = across.ravel()
    flat_temp = temperature_c.ravel()
    indices = np.clip(np.digitize(flat_across, edges) - 1, 0, bin_count - 1)
    profile = np.full(bin_count, np.nan, dtype=np.float64)
    counts = np.zeros(bin_count, dtype=np.int32)
    for index in range(bin_count):
        values = flat_temp[indices == index]
        counts[index] = values.size
        if values.size:
            profile[index] = float(np.median(values))
    valid_bins = np.isfinite(profile) & (counts > 0)
    if valid_bins.sum() < 2:
        return _empty_result({"reason": "insufficient-projection", "power_low": power_low})
    filled = np.interp(np.arange(bin_count), np.flatnonzero(valid_bins), profile[valid_bins])
    smooth_profile = moving_average(filled, 5)
    width_threshold = float(threshold + 0.18 * separation)
    candidate_bins = smooth_profile <= width_threshold

    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, is_candidate in enumerate(candidate_bins):
        if is_candidate and start is None:
            start = index
        if start is not None and (not is_candidate or index == bin_count - 1):
            end = index if not is_candidate else index + 1
            if end > start:
                runs.append((start, end))
            start = None
    if not runs:
        return _empty_result(
            {
                "reason": "no-threshold-run",
                "power_low": power_low,
                "separation_c": separation,
                **bimodality,
            }
        )

    def run_score(run: tuple[int, int]) -> tuple[int, float]:
        start_index, end_index = run
        low_edge = edges[start_index]
        high_edge = edges[end_index]
        overlap_count = int(np.count_nonzero((candidate_across >= low_edge) & (candidate_across <= high_edge)))
        median_level = float(np.nanmedian(smooth_profile[start_index:end_index]))
        return (-overlap_count, median_level)

    chosen = min(runs, key=run_score)
    start_index, end_index = chosen
    bin_width = float(edges[1] - edges[0])
    candidate_low = float(np.percentile(candidate_across, 0.5)) - bin_width * 0.5
    candidate_high = float(np.percentile(candidate_across, 99.5)) + bin_width * 0.5
    low_edge = min(float(edges[start_index]), candidate_low)
    high_edge = max(float(edges[end_index]), candidate_high)
    band_region = (across >= low_edge) & (across <= high_edge)
    thermal_limit = temperature_c <= width_threshold
    mask = band_region & thermal_limit
    mask = binary_closing(mask, 3)
    mask = binary_opening(mask, 3)
    if int(mask.sum()) < max(4, int(config.min_region_pixels)):
        return _empty_result(
            {
                "reason": "regularized-mask-too-small",
                "power_low": power_low,
                "separation_c": separation,
                **bimodality,
            }
        )

    inside = temperature_c[mask]
    outside = temperature_c[~mask]
    if inside.size == 0 or outside.size == 0:
        return _empty_result({"reason": "empty-inside-or-outside", "power_low": power_low})
    inside_median = float(np.median(inside))
    outside_median = float(np.median(outside))
    drop = max(0.0, outside_median - inside_median)
    polygon = oriented_polygon(mask, angle, width, height)
    diagnostics = {
        "reason": "detected",
        "contrast_c": contrast,
        "separation_c": separation,
        "low_fraction": low_fraction,
        "power_low": bool(power_low),
        "width_c": float(high_edge - low_edge),
        "boundary_constraint": "smoothed-neighborhood-gradient-profile",
        "hotspot_guard_pixels": int(
            np.count_nonzero(band_region & ~thermal_limit & (temperature_c > threshold))
        ),
        **bimodality,
    }
    return mask, polygon, float(drop), float(np.degrees(angle) % 180.0), smooth_profile.astype(np.float32), diagnostics
