"""Edge-preserving denoising and its paired quality metrics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .imaging import (
    box_filter,
    gradient_magnitude,
    highpass_residual,
    robust_sigma,
)


@dataclass
class DenoiseResult:
    image: np.ndarray
    parameters: dict[str, Any]
    metrics: dict[str, Any]


def guided_filter(
    image: np.ndarray, radius: int, epsilon: float
) -> np.ndarray:
    guide = np.asarray(image, dtype=np.float64)
    mean_guide = box_filter(guide, radius)
    variance = np.maximum(box_filter(guide * guide, radius) - mean_guide**2, 0.0)
    coefficient = variance / (variance + max(epsilon, 1e-12))
    intercept = mean_guide - coefficient * mean_guide
    mean_coefficient = box_filter(coefficient, radius)
    mean_intercept = box_filter(intercept, radius)
    return mean_coefficient * guide + mean_intercept


def edge_preserving_denoise(
    image: np.ndarray,
    truth_arrays: dict[str, np.ndarray],
    config: dict[str, Any],
) -> DenoiseResult:
    radius = int(config.get("guided_radius", 3))
    noise_scale = float(config.get("epsilon_noise_scale", 1.25))
    flat_mask = np.asarray(truth_arrays["flat_mask"], dtype=bool)
    contour_band = np.asarray(truth_arrays["contour_band"], dtype=bool)

    source = np.asarray(image, dtype=np.float64)
    noise_before = robust_sigma(highpass_residual(source, 2.0)[flat_mask])
    epsilon = max((noise_scale * noise_before) ** 2, 1e-8)
    denoised = np.clip(guided_filter(source, radius, epsilon), 0.0, 1.0)
    noise_after = robust_sigma(highpass_residual(denoised, 2.0)[flat_mask])

    source_gradient = gradient_magnitude(source)
    denoised_gradient = gradient_magnitude(denoised)
    if np.any(contour_band):
        gradient_keep = float(
            np.mean(denoised_gradient[contour_band])
            / max(float(np.mean(source_gradient[contour_band])), 1e-12)
        )
    else:
        gradient_keep = float("nan")
    noise_reduction = (
        float((noise_before - noise_after) / noise_before)
        if noise_before > 1e-12
        else float("nan")
    )
    parameters = {
        "method": "self_guided_filter",
        "guided_radius": radius,
        "epsilon": epsilon,
        "epsilon_noise_scale": noise_scale,
    }
    metrics = {
        "flat_residual_noise_before": noise_before,
        "flat_residual_noise_after": noise_after,
        "flat_residual_noise_reduction": noise_reduction,
        "contour_band_gradient_keep_ratio": gradient_keep,
        "flat_residual_limit": float(config.get("max_flat_residual_noise", 0.012)),
        "gradient_keep_floor": float(config.get("min_gradient_keep_ratio", 0.78)),
    }
    metrics["noise_check_pass"] = bool(
        metrics["flat_residual_noise_after"] <= metrics["flat_residual_limit"]
    )
    metrics["edge_check_pass"] = bool(
        np.isfinite(gradient_keep)
        and gradient_keep >= metrics["gradient_keep_floor"]
    )
    metrics["pass"] = bool(
        metrics["noise_check_pass"] and metrics["edge_check_pass"]
    )
    return DenoiseResult(image=denoised, parameters=parameters, metrics=metrics)

