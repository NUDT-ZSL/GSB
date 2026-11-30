"""Eccentric radial flat-field estimation and verification."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import BusinessError, E_VIGNETTING_ESTIMATE_FAILED
from .imaging import (
    gaussian_blur,
    highpass_residual,
    robust_sigma,
)


@dataclass
class VignettingResult:
    gain: np.ndarray
    corrected: np.ndarray
    model: dict[str, Any]
    metrics: dict[str, Any]


def _radial_quantile_profile(
    x: np.ndarray,
    y: np.ndarray,
    values: np.ndarray,
    center: tuple[float, float],
    width: int,
    height: int,
    bins: int,
    quantile: float,
) -> tuple[np.ndarray, np.ndarray] | None:
    radius_squared = (
        ((x - center[0]) / (0.62 * width)) ** 2
        + ((y - center[1]) / (0.62 * height)) ** 2
    )
    edges = np.linspace(0.0, float(np.percentile(radius_squared, 99.5)), bins + 1)
    bin_index = np.digitize(radius_squared, edges) - 1
    profile_r2: list[float] = []
    profile_value: list[float] = []
    for index in range(bins):
        selected = bin_index == index
        if int(np.count_nonzero(selected)) < 80:
            continue
        profile_r2.append(float(np.median(radius_squared[selected])))
        profile_value.append(float(np.percentile(values[selected], quantile)))
    if len(profile_r2) < 8:
        return None
    return np.asarray(profile_r2), np.asarray(profile_value)


def _fit_radial_profile(
    radius_squared: np.ndarray, values: np.ndarray
) -> tuple[np.ndarray, float]:
    design = np.column_stack(
        (np.ones_like(radius_squared), radius_squared, radius_squared**2)
    )
    target = np.log(np.clip(values, 1e-4, 1.0))
    coefficients, *_ = np.linalg.lstsq(design, target, rcond=None)
    residual = target - design @ coefficients
    return coefficients, float(np.median(np.abs(residual)))


def _gradient_center_prior(
    image: np.ndarray, width: int, height: int
) -> tuple[float, float]:
    low_pass = gaussian_blur(np.asarray(image, dtype=np.float64), 8.0)
    log_image = np.log(np.clip(low_pass, 1e-4, None))
    gradient_y, gradient_x = np.gradient(log_image)
    x_axis = np.arange(width, dtype=np.float64)
    y_axis = np.arange(height, dtype=np.float64)
    margin = 20
    dx_profile = np.asarray(
        [
            np.median(gradient_x[margin:-margin, x])
            for x in range(margin, width - margin)
        ]
    )
    dy_profile = np.asarray(
        [
            np.median(gradient_y[y, margin:-margin])
            for y in range(margin, height - margin)
        ]
    )
    x_fit = x_axis[margin:-margin]
    y_fit = y_axis[margin:-margin]
    fallback = (0.5 * (width - 1), 0.5 * (height - 1))
    try:
        slope_x, intercept_x = np.polyfit(x_fit, dx_profile, 1)
        slope_y, intercept_y = np.polyfit(y_fit, dy_profile, 1)
    except (ValueError, np.linalg.LinAlgError):
        return fallback
    if abs(slope_x) < 1e-9 or abs(slope_y) < 1e-9:
        return fallback
    center_x = float(-intercept_x / slope_x)
    center_y = float(-intercept_y / slope_y)
    if not (0.15 * width < center_x < 0.85 * width):
        center_x = fallback[0]
    if not (0.15 * height < center_y < 0.85 * height):
        center_y = fallback[1]
    return center_x, center_y


def estimate_vignetting_gain(
    image: np.ndarray,
    config: dict[str, Any],
    width: int,
    height: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    search_radius = float(config.get("center_search_radius", 12.0))
    search_step = float(config.get("center_search_step", 3.0))
    max_gain = float(config.get("max_gain", 2.8))
    min_gain = float(config.get("min_gain", 1.0))
    profile_bins = int(config.get("radial_bins", 18))
    quantile = float(config.get("background_quantile", 30.0))
    stride = max(1, int(config.get("sample_stride", 3)))

    image = np.asarray(image, dtype=np.float64)
    height, width = image.shape
    yy, xx = np.mgrid[0:height, 0:width]
    keep = np.zeros_like(xx, dtype=bool)
    keep[24:-24, 24:-24] = True
    keep &= (xx % stride == 0) & (yy % stride == 0)
    x = xx[keep].astype(np.float64)
    y = yy[keep].astype(np.float64)
    values = image[keep]
    center_x0, center_y0 = _gradient_center_prior(image, width, height)
    offsets = np.arange(-search_radius, search_radius + 0.5 * search_step, search_step)
    best: tuple[float, tuple[float, float], np.ndarray] | None = None
    for offset_y in offsets:
        for offset_x in offsets:
            center = (center_x0 + offset_x, center_y0 + offset_y)
            profile = _radial_quantile_profile(
                x,
                y,
                values,
                center,
                width,
                height,
                profile_bins,
                quantile,
            )
            if profile is None:
                continue
            coefficients, score = _fit_radial_profile(*profile)
            candidate_r2 = -float(coefficients[1])
            candidate_r4 = -float(coefficients[2])
            if (
                candidate_r2 < 0.12
                or candidate_r2 > 1.20
                or abs(candidate_r4) > 0.18
            ):
                continue
            if best is None or score < best[0]:
                best = (score, center, coefficients)
    if best is None:
        raise BusinessError(
            E_VIGNETTING_ESTIMATE_FAILED,
            "Radial gain center search did not produce a fit.",
        )

    score, center, coefficients = best
    coefficient_2 = float(-coefficients[1])
    coefficient_4 = float(-coefficients[2])
    if not np.isfinite(coefficient_2) or not np.isfinite(coefficient_4):
        raise BusinessError(
            E_VIGNETTING_ESTIMATE_FAILED,
            "Radial gain coefficients are not finite.",
        )
    if coefficient_2 <= 0.015 or coefficient_2 > 2.0:
        raise BusinessError(
            E_VIGNETTING_ESTIMATE_FAILED,
            "Estimated radial darkening is outside the supported range.",
            {"coefficient_2": coefficient_2, "coefficient_4": coefficient_4},
        )

    x = np.arange(width, dtype=np.float64)[None, :]
    y = np.arange(height, dtype=np.float64)[:, None]
    sx = (x - center[0]) / (0.62 * width)
    sy = (y - center[1]) / (0.62 * height)
    r2 = sx * sx + sy * sy
    raw_gain = np.exp(coefficient_2 * r2 + coefficient_4 * r2 * r2)
    gain = np.clip(raw_gain, min_gain, max_gain)
    clipped = float(np.mean(raw_gain > max_gain))
    model = {
        "type": "eccentric_radial_polynomial",
        "center": [round(center[0], 6), round(center[1], 6)],
        "coefficient_r2": round(coefficient_2, 8),
        "coefficient_r4": round(coefficient_4, 8),
        "normalization": {"x": 0.62 * width, "y": 0.62 * height},
        "fit_median_abs_log_residual": round(score, 8),
        "gain_min": round(float(gain.min()), 8),
        "gain_max": round(float(gain.max()), 8),
        "gain_cap": max_gain,
        "clipped_fraction": round(clipped, 8),
    }
    return gain, model


def _background_nonuniformity(image: np.ndarray, mask: np.ndarray) -> float:
    field = gaussian_blur(np.asarray(image, dtype=np.float64), 7.0)
    values = field[mask]
    if values.size < 16:
        return float("nan")
    mean = float(np.mean(values))
    if abs(mean) < 1e-9:
        return float("nan")
    return float(np.std(values) / mean)


def _ball_nonuniformity(image: np.ndarray, labels: np.ndarray) -> float:
    values: list[float] = []
    for label in np.unique(labels):
        if label == 0:
            continue
        selected = np.asarray(image, dtype=np.float64)[labels == label]
        if selected.size:
            values.append(float(np.percentile(selected, 50.0)))
    if len(values) < 2:
        return float("nan")
    values_array = np.asarray(values, dtype=np.float64)
    mean = float(np.mean(values_array))
    if abs(mean) < 1e-9:
        return float("nan")
    return float(np.std(values_array) / mean)


def _reduction(before: float, after: float) -> float:
    if not np.isfinite(before) or before <= 1e-9:
        return float("nan")
    return float((before - after) / before)


def apply_flat_field(
    raw: np.ndarray,
    truth_arrays: dict[str, np.ndarray],
    config: dict[str, Any],
    reference: np.ndarray | None = None,
) -> VignettingResult:
    height, width = raw.shape
    gain, model = estimate_vignetting_gain(raw, config, width, height)
    corrected = np.clip(np.asarray(raw, dtype=np.float64) * gain, 0.0, 1.0)
    flat_mask = np.asarray(truth_arrays["flat_mask"], dtype=bool)
    ball_labels = np.asarray(truth_arrays["ball_labels"], dtype=np.uint8)
    gain_truth = np.asarray(truth_arrays["gain_truth"], dtype=np.float64)
    corrected_by_truth = np.clip(
        np.asarray(raw, dtype=np.float64) * gain_truth, 0.0, 1.0
    )

    before_background = _background_nonuniformity(raw, flat_mask)
    after_background = _background_nonuniformity(corrected, flat_mask)
    before_ball = _ball_nonuniformity(raw, ball_labels)
    after_ball = _ball_nonuniformity(corrected, ball_labels)
    truth_background = _background_nonuniformity(corrected_by_truth, flat_mask)
    truth_ball = _ball_nonuniformity(corrected_by_truth, ball_labels)
    reference_background = (
        _background_nonuniformity(reference, flat_mask)
        if reference is not None
        else float("nan")
    )
    reference_ball = (
        _ball_nonuniformity(reference, ball_labels)
        if reference is not None
        else float("nan")
    )
    background_reduction = _reduction(before_background, after_background)
    ball_reduction = _reduction(before_ball, after_ball)

    flat_residual = highpass_residual(raw, 2.0)[flat_mask]
    noise_estimate = robust_sigma(flat_residual)
    gain_truth_normalized = gain_truth / max(float(np.median(gain_truth)), 1e-9)
    gain_estimate_normalized = gain / max(float(np.median(gain)), 1e-9)
    gain_mae = float(np.mean(np.abs(gain_estimate_normalized - gain_truth_normalized)))
    gain_correlation = float(
        np.corrcoef(gain_estimate_normalized.ravel(), gain_truth_normalized.ravel())[0, 1]
    )
    metrics = {
        "background_nonuniformity_before": before_background,
        "background_nonuniformity_after": after_background,
        "background_nonuniformity_reduction": background_reduction,
        "ball_nonuniformity_before": before_ball,
        "ball_nonuniformity_after": after_ball,
        "ball_nonuniformity_reduction": ball_reduction,
        "background_nonuniformity_truth_corrected": truth_background,
        "ball_nonuniformity_truth_corrected": truth_ball,
        "background_nu_delta_vs_truth_corrected": abs(
            after_background - truth_background
        ),
        "ball_nu_delta_vs_truth_corrected": abs(after_ball - truth_ball),
        "background_nonuniformity_reference_intrinsic": reference_background,
        "ball_nonuniformity_reference_intrinsic": reference_ball,
        "background_nonuniformity_reduction_over_intrinsic": (
            (
                math.sqrt(
                    max(before_background**2 - reference_background**2, 0.0)
                )
                - math.sqrt(
                    max(after_background**2 - reference_background**2, 0.0)
                )
            )
            / max(
                math.sqrt(
                    max(before_background**2 - reference_background**2, 0.0)
                ),
                1e-12,
            )
            if np.isfinite(reference_background)
            else float("nan")
        ),
        "ball_nonuniformity_reduction_over_intrinsic": (
            (
                math.sqrt(max(before_ball**2 - reference_ball**2, 0.0))
                - math.sqrt(max(after_ball**2 - reference_ball**2, 0.0))
            )
            / max(
                math.sqrt(max(before_ball**2 - reference_ball**2, 0.0)),
                1e-12,
            )
            if np.isfinite(reference_ball)
            else float("nan")
        ),
        "gain_truth_mae_normalized": gain_mae,
        "gain_truth_correlation": gain_correlation,
        "sensor_noise_sigma_before": noise_estimate,
        "estimated_noise_after_at_cap": noise_estimate * float(model["gain_max"]),
        "gain_cap_respected": bool(float(model["gain_max"]) <= float(model["gain_cap"]) + 1e-9),
    }
    return VignettingResult(gain=gain, corrected=corrected, model=model, metrics=metrics)

