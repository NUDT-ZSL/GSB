from __future__ import annotations

from typing import Any

import numpy as np

from .image_ops import erode_mask, gaussian_smooth, mask_boundary, sample_bilinear


def boundary_normals(mask: np.ndarray, smooth_sigma: float = 0.9) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    smoothed = gaussian_smooth(mask.astype(np.float64), smooth_sigma)
    gradient_y, gradient_x = np.gradient(smoothed)
    boundary = mask_boundary(mask)
    coords = np.argwhere(boundary)
    normals_x = np.empty(len(coords), dtype=np.float64)
    normals_y = np.empty(len(coords), dtype=np.float64)
    for index, (row, col) in enumerate(coords):
        gx = float(gradient_x[row, col])
        gy = float(gradient_y[row, col])
        norm = float(np.hypot(gx, gy))
        if norm > 1e-8:
            normals_x[index] = -gx / norm
            normals_y[index] = -gy / norm
        else:
            normals_x[index] = 1.0
            normals_y[index] = 0.0
    return coords, normals_x, normals_y


def check_mixing_monotonic(
    mix: np.ndarray,
    bleed_mask: np.ndarray,
    analysis: dict[str, Any],
) -> dict[str, Any]:
    tolerance = float(analysis.get("monotone_violation_tolerance", 0.015))
    min_fraction = float(analysis.get("monotone_min_fraction", 0.82))
    boundary_margin = float(analysis.get("boundary_inner_outer_margin", 0.02))
    stride = max(1, int(analysis.get("monotone_sample_stride", 2)))

    boundary = mask_boundary(bleed_mask)
    coords = np.argwhere(boundary)
    if len(coords) == 0:
        return {
            "status": "E_MONOTONE",
            "code": "E_MONOTONE",
            "message": "洇散边界掩码为空，无法核验两侧过渡",
            "first_violation": None,
            "checked_boundary_samples": 0,
        }
    coords = coords[::stride]
    _, normal_x, normal_y = boundary_normals(bleed_mask, smooth_sigma=1.1)
    normal_x = normal_x[::stride]
    normal_y = normal_y[::stride]

    t_values = np.arange(-8.0, 13.0, 1.0)
    inner_mask = t_values <= -1.0
    outer_mask = t_values >= 1.0
    transition_count = 0
    violation_count = 0
    first_violation: dict[str, Any] | None = None
    inner_values: list[float] = []
    outer_values: list[float] = []

    for index, (row, col) in enumerate(coords):
        x = float(col)
        y = float(row)
        px = x + normal_x[index] * t_values
        py = y + normal_y[index] * t_values
        profile = sample_bilinear(mix, px, py)
        profile = np.convolve(profile, np.array([0.25, 0.5, 0.25]), mode="same")
        inner_values.extend(profile[inner_mask].tolist())
        outer_values.extend(profile[outer_mask].tolist())

        for transition_index in range(len(t_values) - 1):
            delta = float(profile[transition_index + 1] - profile[transition_index])
            transition_count += 1
            if delta > tolerance:
                violation_count += 1
                if first_violation is None:
                    first_violation = {
                        "row": int(row),
                        "col": int(col),
                        "x": int(col),
                        "y": int(row),
                        "normal_x": round(float(normal_x[index]), 6),
                        "normal_y": round(float(normal_y[index]), 6),
                        "offset_before_px": float(t_values[transition_index]),
                        "offset_after_px": float(t_values[transition_index + 1]),
                        "mix_before": round(float(profile[transition_index]), 6),
                        "mix_after": round(float(profile[transition_index + 1]), 6),
                        "increase": round(delta, 6),
                    }

    inner_mean = float(np.mean(inner_values)) if inner_values else 0.0
    outer_mean = float(np.mean(outer_values)) if outer_values else 0.0
    monotone_fraction = 1.0 - violation_count / max(transition_count, 1)
    direction_ok = inner_mean > outer_mean + boundary_margin
    passed = monotone_fraction >= min_fraction and direction_ok
    result = {
        "status": "OK" if passed else "E_MONOTONE",
        "code": "OK" if passed else "E_MONOTONE",
        "message": "边界两侧混合比例沿外法向总体单调下降，且边界内高于边界外"
        if passed
        else "混合比例过渡方向或内外高低关系不满足要求",
        "checked_boundary_samples": int(len(coords)),
        "transitions_checked": int(transition_count),
        "violations": int(violation_count),
        "monotone_fraction": round(float(monotone_fraction), 6),
        "tolerance": tolerance,
        "inner_mean_mix": round(inner_mean, 6),
        "outer_mean_mix": round(outer_mean, 6),
        "inner_outer_margin": round(inner_mean - outer_mean, 6),
        "first_violation": first_violation,
    }
    if not passed and first_violation is None:
        result["first_violation"] = {
            "reason": "aggregate_direction_failed",
            "inner_mean_mix": result["inner_mean_mix"],
            "outer_mean_mix": result["outer_mean_mix"],
        }
    return result


def measure_stroke_boundary_offset(
    stroke_mask: np.ndarray,
    mix: np.ndarray,
    analysis: dict[str, Any],
    *,
    max_samples: int = 180,
) -> dict[str, Any]:
    coords, normal_x, normal_y = boundary_normals(stroke_mask, smooth_sigma=0.8)
    if len(coords) > max_samples:
        stride = max(1, int(np.ceil(len(coords) / max_samples)))
        selected = np.arange(0, len(coords), stride)
        coords = coords[selected]
        normal_x = normal_x[selected]
        normal_y = normal_y[selected]

    t_values = np.arange(-3.0, 10.01, 0.5)
    step = float(t_values[1] - t_values[0])
    search_indices = np.where((t_values >= 0.0) & (t_values <= 9.0))[0]
    min_response = float(analysis.get("offset_min_gradient_response", 0.012))

    sample_rows: list[dict[str, Any]] = []
    peaks: list[float] = []
    scores: list[float] = []
    for index, (row, col) in enumerate(coords):
        x = float(col)
        y = float(row)
        profile = sample_bilinear(mix, x + normal_x[index] * t_values, y + normal_y[index] * t_values)
        profile = np.convolve(profile, np.array([0.2, 0.6, 0.2]), mode="same")
        derivative = np.gradient(profile, step)
        response = -derivative
        local_index = int(search_indices[int(np.argmax(response[search_indices]))])
        peak_score = float(response[local_index])
        if peak_score < min_response:
            continue
        refined_index = local_index
        if 0 < local_index < len(t_values) - 1:
            y0 = float(response[local_index - 1])
            y1 = float(response[local_index])
            y2 = float(response[local_index + 1])
            denominator = y0 - 2.0 * y1 + y2
            if abs(denominator) > 1e-12:
                delta = 0.5 * (y0 - y2) / denominator
                delta = float(np.clip(delta, -0.5, 0.5))
                refined_offset = float(t_values[local_index] + delta * step)
            else:
                refined_offset = float(t_values[local_index])
        else:
            refined_offset = float(t_values[local_index])
        peaks.append(refined_offset)
        scores.append(peak_score)
        sample_rows.append(
            {
                "row": int(row),
                "col": int(col),
                "x": int(col),
                "y": int(row),
                "normal_x": round(float(normal_x[index]), 6),
                "normal_y": round(float(normal_y[index]), 6),
                "offset_estimate_px": round(refined_offset, 4),
                "gradient_projection": round(peak_score, 6),
            }
        )

    if not peaks:
        return {
            "status": "E_OFFSET",
            "estimated_offset_px": None,
            "sample_count": int(len(coords)),
            "valid_sample_count": 0,
            "median_offset_px": None,
            "q10_offset_px": None,
            "q90_offset_px": None,
            "mean_gradient_projection": None,
            "samples": sample_rows,
        }
    peak_array = np.asarray(peaks, dtype=np.float64)
    return {
        "status": "OK",
        "estimated_offset_px": round(float(np.median(peak_array)), 4),
        "sample_count": int(len(coords)),
        "valid_sample_count": int(len(peaks)),
        "median_offset_px": round(float(np.median(peak_array)), 4),
        "q10_offset_px": round(float(np.percentile(peak_array, 10)), 4),
        "q90_offset_px": round(float(np.percentile(peak_array, 90)), 4),
        "mean_gradient_projection": round(float(np.mean(scores)), 6),
        "samples": sample_rows,
    }


def compute_continuity_score(stroke_mask: np.ndarray, mix: np.ndarray, offset_info: dict[str, Any], analysis: dict[str, Any]) -> dict[str, Any]:
    core = erode_mask(stroke_mask, iterations=2)
    if int(core.sum()) < 100:
        core = stroke_mask.astype(bool)
    values = mix[core]
    threshold = float(analysis.get("continuity_ink_threshold", 0.35))
    coverage = float(np.mean(values > threshold)) if values.size else 0.0
    gradient_y, gradient_x = np.gradient(mix)
    gradient_strength = np.sqrt(gradient_x * gradient_x + gradient_y * gradient_y)
    mean_gradient = float(gradient_strength[core].mean()) if core.any() else 1.0
    smoothness = float(np.exp(-mean_gradient / float(analysis.get("continuity_gradient_scale", 0.055))))
    sampled = max(1, int(offset_info.get("sample_count", 1)))
    edge_continuity = float(offset_info.get("valid_sample_count", 0)) / sampled
    score = float(
        0.45 * coverage
        + 0.35 * smoothness
        + 0.20 * np.clip(edge_continuity, 0.0, 1.0)
    )
    return {
        "continuity_score": round(float(np.clip(score, 0.0, 1.0)), 4),
        "coverage_ratio": round(coverage, 6),
        "core_mean_mix": round(float(values.mean()), 6) if values.size else 0.0,
        "core_mix_std": round(float(values.std()), 6) if values.size else 0.0,
        "mean_core_gradient": round(mean_gradient, 6),
        "smoothness_component": round(smoothness, 6),
        "edge_continuity_component": round(edge_continuity, 6),
        "continuity_threshold": threshold,
    }


def build_offset_rows(
    measurements: dict[int, dict[str, Any]],
    truth_by_stroke: dict[str, dict[str, Any]],
    tolerance_px: float,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for stroke_id in sorted(measurements):
        info = measurements[stroke_id]
        truth = truth_by_stroke.get(str(stroke_id), {})
        truth_offset = float(truth.get("gradient_offset_truth_px", np.nan))
        estimate = info.get("estimated_offset_px")
        if estimate is None:
            error = None
            status = "ANOMALOUS"
        else:
            error = abs(float(estimate) - truth_offset) if np.isfinite(truth_offset) else None
            status = "OK" if error is not None and error <= tolerance_px else "ANOMALOUS"
        rows.append(
            {
                "stroke_id": int(stroke_id),
                "estimated_offset_px": estimate,
                "truth_offset_px": round(truth_offset, 4) if np.isfinite(truth_offset) else None,
                "abs_error_px": round(error, 4) if error is not None else None,
                "tolerance_px": float(tolerance_px),
                "sample_count": info.get("sample_count"),
                "valid_sample_count": info.get("valid_sample_count"),
                "q10_offset_px": info.get("q10_offset_px"),
                "q90_offset_px": info.get("q90_offset_px"),
                "mean_gradient_projection": info.get("mean_gradient_projection"),
                "status": status,
            }
        )
    return rows
