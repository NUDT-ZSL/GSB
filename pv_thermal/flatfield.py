from __future__ import annotations

from typing import Any

import numpy as np

from .config import AnalysisConfig
from .generator import normalized_coordinates
from .morphology import grayscale_opening


def default_kernel(height: int, width: int) -> int:
    candidate = max(17, min(height, width) // 3)
    return candidate + 1 if candidate % 2 == 0 else candidate


def _radial_design(
    x: np.ndarray,
    y: np.ndarray,
    center: tuple[float, float],
    degree: int,
) -> np.ndarray:
    radius2 = (x - center[0]) ** 2 + (y - center[1]) ** 2
    columns = [np.ones_like(radius2)]
    power = radius2
    for _ in range(degree):
        columns.append(power)
        power = power * radius2
    return np.stack([column.ravel() for column in columns], axis=1)


def _robust_fit(design: np.ndarray, values: np.ndarray) -> tuple[np.ndarray, float]:
    weights = np.ones(values.size, dtype=np.float64)
    coefficients = np.zeros(design.shape[1], dtype=np.float64)
    residual = np.zeros_like(values)
    for iteration in range(5):
        weighted_design = design * weights[:, None]
        weighted_values = values * weights
        coefficients, *_ = np.linalg.lstsq(weighted_design, weighted_values, rcond=None)
        residual = values - design @ coefficients
        if iteration == 4:
            break
        center = float(np.median(residual))
        scale = 1.4826 * float(np.median(np.abs(residual - center))) + 1.0e-9
        normalized = (residual - center) / (2.8 * scale)
        weights = 1.0 / (1.0 + normalized**2)
    score = float(np.median(np.abs(residual)))
    return coefficients, score


def _fallback_correction(
    raw_c: np.ndarray,
    background_c: np.ndarray,
    cap: float,
    floor: float,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    finite_background = background_c[np.isfinite(background_c) & (background_c > 1.0e-6)]
    if finite_background.size == 0 or float(np.max(np.abs(raw_c))) < 1.0e-6:
        gain = np.ones_like(raw_c, dtype=np.float32)
        return raw_c.copy(), gain, {"fallback_reason": "zero-or-empty-frame"}
    reference = max(float(np.median(finite_background)), 1.0e-6)
    gain = np.asarray(background_c / reference, dtype=np.float64)
    gain = np.clip(gain, floor, cap)
    corrected = raw_c / gain
    return corrected, gain.astype(np.float32), {"fallback_reason": "fit-residual"}


def fit_and_flatfield(
    raw_mk: np.ndarray,
    config: AnalysisConfig,
    *,
    gain_peak_reference: float,
    gain_adjustment: float = 1.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, Any], bool]:
    """Estimate a decentered radial gain and divide it out.

    Returns ``(corrected_mk_float, background_mk, gain_field, parameters,
    fallback)``.
    """

    raw_c = np.asarray(raw_mk, dtype=np.float64) / 1000.0
    height, width = raw_c.shape
    kernel = config.morphological_kernel or default_kernel(height, width)
    background = grayscale_opening(raw_c, kernel)
    xx, yy = normalized_coordinates(height, width)
    x_flat = xx.ravel()
    y_flat = yy.ravel()
    values = background.ravel()
    cap = max(config.gain_cap_multiplier * max(float(gain_peak_reference), 0.1), 0.1)
    floor = min(max(config.gain_floor, 0.02), cap)

    if float(np.max(np.abs(raw_c))) < 1.0e-6 or float(np.max(background) - np.min(background)) < 1.0e-9:
        corrected, gain, params = _fallback_correction(raw_c, background, cap, floor)
        params.update(
            {
                "order": int(config.radial_order),
                "coefficients": [1.0] + [0.0] * int(config.radial_order),
                "peak_gain": float(np.max(gain)),
                "offset_x": 0.0,
                "offset_y": 0.0,
                "fit_residual": 0.0,
                "fit_tolerance": float(config.fit_residual_tolerance),
                "gain_cap": float(cap),
                "gain_adjustment": float(gain_adjustment),
                "fallback": True,
            }
        )
        return corrected * 1000.0, background.astype(np.float32) * 1000.0, gain, params, True

    step = max(float(config.center_grid_step), 0.01)
    radius = max(float(config.center_grid_radius), step)
    offsets = np.arange(-radius, radius + step * 0.5, step)
    best: tuple[float, tuple[float, float], np.ndarray, np.ndarray] | None = None
    for center_x in offsets:
        for center_y in offsets:
            design = _radial_design(
                x_flat,
                y_flat,
                (float(center_x), float(center_y)),
                int(config.radial_order),
            )
            coefficients, residual_score = _robust_fit(design, values)
            if best is None or residual_score < best[0]:
                best = (
                    residual_score,
                    (float(center_x), float(center_y)),
                    coefficients,
                    design,
                )

    assert best is not None
    residual_abs, center, coefficients, design = best
    fitted_background = (design @ coefficients).reshape(height, width)
    reference_value = max(float(np.percentile(fitted_background, 99.0)), 1.0e-6)
    relative_gain = np.asarray(fitted_background / reference_value, dtype=np.float64)
    relative_gain *= float(gain_adjustment)
    relative_gain = np.clip(relative_gain, floor, cap)
    residual_ratio = residual_abs / max(float(np.median(np.abs(values))), 1.0e-6)

    fallback = (
        not bool(np.all(np.isfinite(relative_gain)))
        or residual_ratio > float(config.fit_residual_tolerance)
        or float(np.min(relative_gain)) <= 0.0
    )

    if fallback:
        corrected, gain, fallback_params = _fallback_correction(raw_c, background, cap, floor)
        gain = gain.astype(np.float32)
        params = {
            "order": int(config.radial_order),
            "coefficients": [
                float(value / reference_value) * float(gain_adjustment)
                for value in coefficients
            ],
            "peak_gain": float(np.max(gain)),
            "offset_x": float(center[0]),
            "offset_y": float(center[1]),
            "fit_residual": float(residual_ratio),
            "fit_tolerance": float(config.fit_residual_tolerance),
            "gain_cap": float(cap),
            "gain_adjustment": float(gain_adjustment),
            "fallback": True,
            **fallback_params,
        }
        return corrected * 1000.0, background.astype(np.float32) * 1000.0, gain, params, True

    gain = relative_gain.astype(np.float32)
    corrected = raw_c / relative_gain
    params = {
        "order": int(config.radial_order),
        "coefficients": [
            float(value / reference_value) * float(gain_adjustment)
            for value in coefficients
        ],
        "peak_gain": float(np.max(gain)),
        "offset_x": float(center[0]),
        "offset_y": float(center[1]),
        "fit_residual": float(residual_ratio),
        "fit_tolerance": float(config.fit_residual_tolerance),
        "gain_cap": float(cap),
        "gain_adjustment": float(gain_adjustment),
        "fallback": False,
    }
    return corrected * 1000.0, background.astype(np.float32) * 1000.0, gain, params, False
