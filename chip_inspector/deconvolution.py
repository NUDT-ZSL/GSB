"""Defocus estimation and regularized Richardson-Lucy restoration."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import (
    BusinessError,
    E_DECONV_EDGE_CONFLICT,
    E_DECONV_ESTIMATE_FAILED,
    E_DECONV_PARAMS_OUT_OF_RANGE,
)
from .imaging import (
    bilinear_sample,
    dilate_binary,
    gaussian_blur,
    gradient_magnitude,
    gradients,
    percentile_or_nan,
)


@dataclass
class DeconvolutionEstimate:
    parameters: dict[str, Any]
    diagnostics: dict[str, Any]


def _filter_convolution(image: np.ndarray, sigma: float) -> np.ndarray:
    return gaussian_blur(image, sigma)


def richardson_lucy_deconvolve(
    image: np.ndarray,
    sigma: float,
    iterations: int,
    relaxation: float,
    epsilon: float,
) -> np.ndarray:
    """Execute RL using an explicitly supplied, already-estimated PSF."""

    observed = np.clip(np.asarray(image, dtype=np.float64), 0.0, 1.0)
    estimate = observed.copy()
    for _ in range(max(1, int(iterations))):
        blurred = _filter_convolution(estimate, sigma)
        ratio = observed / np.maximum(blurred, epsilon)
        correction = _filter_convolution(ratio, sigma)
        estimate = np.clip(
            estimate * np.power(np.maximum(correction, 1e-9), relaxation), 0.0, 1.0
        )
    return estimate


def _profile_sigma(
    gradient: np.ndarray, gx: np.ndarray, gy: np.ndarray, config: dict[str, Any]
) -> tuple[float, int]:
    threshold = float(np.percentile(gradient, float(config.get("edge_percentile", 94.0))))
    peak = gradient >= threshold
    height, width = gradient.shape
    ys, xs = np.nonzero(peak)
    if len(xs) == 0:
        return float("nan"), 0
    order = np.argsort(gradient[ys, xs])[::-1]
    max_points = int(config.get("profile_edge_points", 160))
    offsets = np.arange(-3.0, 3.01, 0.5, dtype=np.float64)
    sigmas: list[float] = []
    for index in order[:max_points]:
        y = float(ys[index])
        x = float(xs[index])
        norm = math.hypot(float(gx[ys[index], xs[index]]), float(gy[ys[index], xs[index]]))
        if norm <= 1e-9:
            continue
        nx = float(gx[ys[index], xs[index]]) / norm
        ny = float(gy[ys[index], xs[index]]) / norm
        px = x + offsets * nx
        py = y + offsets * ny
        if (
            px.min() < 1
            or py.min() < 1
            or px.max() > width - 2
            or py.max() > height - 2
        ):
            continue
        profile = bilinear_sample(gradient, px, py)
        baseline = float(np.percentile(profile, 10.0))
        profile = np.maximum(profile - baseline, 0.0)
        total = float(profile.sum())
        if total <= 1e-10:
            continue
        mean = float(np.sum(profile * offsets) / total)
        variance = float(np.sum(profile * (offsets - mean) ** 2) / total)
        sigma = math.sqrt(max(variance, 0.0))
        if 0.2 <= sigma <= 4.0:
            sigmas.append(sigma)
    if len(sigmas) < 12:
        return float("nan"), len(sigmas)
    return float(np.median(np.asarray(sigmas))), len(sigmas)


def _detect_ball_candidates(
    image: np.ndarray, config: dict[str, Any]
) -> list[tuple[float, float]]:
    smoothed = gaussian_blur(image, float(config.get("ball_detection_sigma", 10.0)))
    flattened = smoothed.ravel()
    order = np.argsort(flattened)[::-1]
    threshold = float(config.get("ball_peak_threshold", 0.42))
    minimum_distance = float(config.get("ball_min_center_distance", 26.0))
    candidates: list[tuple[float, float]] = []
    width = smoothed.shape[1]
    for index in order:
        if float(flattened[index]) < threshold:
            break
        y, x = divmod(int(index), width)
        if all(
            (x - center_x) ** 2 + (y - center_y) ** 2
            > minimum_distance**2
            for center_x, center_y in candidates
        ):
            candidates.append((float(x), float(y)))
        if len(candidates) >= int(config.get("ball_candidate_limit", 8)):
            break
    return candidates


def _circle_fit(points: np.ndarray) -> tuple[float, float, float] | None:
    points = np.asarray(points, dtype=np.float64)
    if len(points) < 20:
        return None
    center_x = 0.0
    center_y = 0.0
    radius = 0.0
    keep = np.ones(len(points), dtype=bool)
    for _ in range(2):
        selected = points[keep]
        if len(selected) < 20:
            return None
        design = np.column_stack(
            (selected[:, 0], selected[:, 1], np.ones(len(selected)))
        )
        target = -(selected[:, 0] ** 2 + selected[:, 1] ** 2)
        coefficients, *_ = np.linalg.lstsq(design, target, rcond=None)
        center_x = -0.5 * coefficients[0]
        center_y = -0.5 * coefficients[1]
        radius_squared = center_x * center_x + center_y * center_y - coefficients[2]
        if radius_squared <= 0:
            return None
        radius = math.sqrt(radius_squared)
        residual = np.abs(
            np.hypot(selected[:, 0] - center_x, selected[:, 1] - center_y)
            - radius
        )
        keep = residual <= np.percentile(residual, 82.0)
    return center_x, center_y, radius


def _refine_ball_circle(
    image: np.ndarray,
    initial_center: tuple[float, float],
    config: dict[str, Any],
) -> tuple[float, float, float] | None:
    center_x, center_y = initial_center
    radius = float(config.get("ball_initial_radius", 21.0))
    radius_scan = np.arange(
        float(config.get("ball_radius_scan_min", 8.0)),
        float(config.get("ball_radius_scan_max", 38.0)) + 0.001,
        0.25,
    )
    angles = np.linspace(
        0.0,
        2.0 * math.pi,
        int(config.get("ball_edge_angles", 64)),
        endpoint=False,
    )
    for _ in range(int(config.get("ball_circle_refinement_passes", 2))):
        edge_points: list[tuple[float, float]] = []
        for angle in angles:
            x = center_x + radius_scan * math.cos(angle)
            y = center_y + radius_scan * math.sin(angle)
            profile = bilinear_sample(image, x, y)
            slope = np.gradient(profile, radius_scan)
            indices = np.where(slope < -0.002)[0]
            if len(indices) == 0:
                continue
            selected = int(indices[np.argmin(slope[indices])])
            edge_points.append(
                (
                    center_x + radius_scan[selected] * math.cos(angle),
                    center_y + radius_scan[selected] * math.sin(angle),
                )
            )
        fit = _circle_fit(np.asarray(edge_points, dtype=np.float64))
        if fit is None:
            return None
        center_x, center_y, radius = fit
    return center_x, center_y, radius


def _ball_edge_width_sigma(
    image: np.ndarray,
    center: tuple[float, float],
    radius: float,
    config: dict[str, Any],
) -> tuple[float, int]:
    angles = np.linspace(
        0.0,
        2.0 * math.pi,
        int(config.get("ball_edge_width_angles", 72)),
        endpoint=False,
    )
    scan = np.linspace(radius - 5.0, radius + 5.0, 101)
    sigmas: list[float] = []
    for angle in angles:
        x = center[0] + scan * math.cos(angle)
        y = center[1] + scan * math.sin(angle)
        profile = bilinear_sample(image, x, y)
        inner = float(np.median(profile[:20]))
        outer = float(np.median(profile[-20:]))
        if inner < outer + 0.08:
            continue
        high_level = inner + 0.1 * (outer - inner)
        low_level = inner + 0.9 * (outer - inner)
        high_indices = np.where(profile <= high_level)[0]
        if len(high_indices) == 0:
            continue
        high_index = int(high_indices[0])
        low_indices = np.where(
            (profile <= low_level) & (np.arange(len(profile)) >= high_index)
        )[0]
        if len(low_indices) == 0:
            continue
        low_index = int(low_indices[0])
        if low_index <= high_index:
            continue
        if high_index > 0:
            high_radius = float(
                np.interp(
                    high_level,
                    [profile[high_index - 1], profile[high_index]],
                    [scan[high_index - 1], scan[high_index]],
                )
            )
        else:
            high_radius = float(scan[high_index])
        if low_index > 0:
            low_radius = float(
                np.interp(
                    low_level,
                    [profile[low_index - 1], profile[low_index]],
                    [scan[low_index - 1], scan[low_index]],
                )
            )
        else:
            low_radius = float(scan[low_index])
        width = low_radius - high_radius
        if 0.1 < width < 8.0:
            sigmas.append(width / 2.563)
    if len(sigmas) < 12:
        return float("nan"), len(sigmas)
    return float(np.median(np.asarray(sigmas))), len(sigmas)


def _estimate_ball_edge_sigma(
    image: np.ndarray, config: dict[str, Any]
) -> tuple[float, dict[str, Any]]:
    candidates = _detect_ball_candidates(image, config)
    ball_sigmas: list[float] = []
    details: list[dict[str, Any]] = []
    edge_samples = 0
    for candidate in candidates:
        fitted = _refine_ball_circle(image, candidate, config)
        if fitted is None:
            continue
        center_x, center_y, radius = fitted
        sigma, sample_count = _ball_edge_width_sigma(
            image, (center_x, center_y), radius, config
        )
        if np.isfinite(sigma) and sample_count >= 12:
            ball_sigmas.append(sigma)
            edge_samples += sample_count
        details.append(
            {
                "initial_center": list(candidate),
                "refined_center": [center_x, center_y],
                "radius": radius,
                "edge_width_sigma": sigma,
                "edge_profile_count": sample_count,
            }
        )
    minimum_balls = int(config.get("minimum_ball_edge_objects", 2))
    if len(ball_sigmas) < minimum_balls:
        raise BusinessError(
            E_DECONV_ESTIMATE_FAILED,
            "Too few high-reflectance ball edges for local defocus estimation.",
            {
                "candidate_count": len(candidates),
                "usable_ball_count": len(ball_sigmas),
                "minimum_ball_count": minimum_balls,
            },
        )
    raw_sigma = float(np.median(np.asarray(ball_sigmas)))
    calibrated = (
        float(config.get("ball_width_sigma_slope", 1.474)) * raw_sigma
        + float(config.get("ball_width_sigma_intercept", -0.741))
    )
    diagnostics = {
        "ball_count": len(ball_sigmas),
        "ball_candidate_count": len(candidates),
        "ball_edge_profile_samples": edge_samples,
        "ball_edge_width_sigma_raw": raw_sigma,
        "ball_edge_width_sigma_calibrated": calibrated,
        "ball_details": details,
    }
    return calibrated, diagnostics


def estimate_deconvolution_parameters(
    image: np.ndarray,
    config: dict[str, Any],
) -> DeconvolutionEstimate:
    array = np.asarray(image, dtype=np.float64)
    gradient = gradient_magnitude(array)
    gx, gy = gradients(array)
    bright_threshold = float(
        np.percentile(array, float(config.get("highlight_percentile", 78.0)))
    )
    highlight = array >= bright_threshold
    highlight_band = dilate_binary(highlight, int(config.get("highlight_dilate", 2)))
    edge_mask = highlight_band & (
        gradient >= float(np.percentile(gradient, float(config.get("edge_percentile", 94.0))))
    )
    edge_count = int(np.count_nonzero(edge_mask))
    if edge_count < int(config.get("min_highlight_edge_pixels", 80)):
        raise BusinessError(
            E_DECONV_ESTIMATE_FAILED,
            "Insufficient high-reflectance edge support for defocus estimation.",
            {"edge_count": edge_count},
        )

    gradient_1 = gaussian_blur(gradient, 1.5)
    gradient_2 = gaussian_blur(gradient, 3.0)
    energy_1 = float(np.mean(gradient_1[edge_mask] ** 2))
    energy_2 = float(np.mean(gradient_2[edge_mask] ** 2))
    if energy_2 <= 1e-12:
        raise BusinessError(
            E_DECONV_ESTIMATE_FAILED,
            "Defocus scale metric has no usable edge energy.",
            {"edge_energy_small": energy_2},
        )
    ratio = math.sqrt(energy_1 / energy_2)
    if not (1.02 < ratio < 1.985):
        raise BusinessError(
            E_DECONV_ESTIMATE_FAILED,
            "Multi-scale gradient ratio is outside the calibration domain.",
            {"multi_scale_ratio": ratio},
        )
    sigma_scale_raw = math.sqrt(
        max((9.0 - 2.25 * ratio * ratio) / max(ratio * ratio - 1.0, 1e-6), 1e-8)
    )
    sigma_scale = sigma_scale_raw * float(
        config.get("multiscale_sigma_calibration", 0.35)
    )
    sigma_profile, ball_diagnostics = _estimate_ball_edge_sigma(array, config)
    estimated_sigma = sigma_profile + float(config.get("sigma_operational_bias", 0.18))

    consistency_tolerance = float(config.get("edge_consistency_tolerance", 0.48))
    difference = abs(sigma_scale - estimated_sigma)
    if difference > consistency_tolerance:
        raise BusinessError(
            E_DECONV_EDGE_CONFLICT,
            "Gradient-window and defocus-scale estimates conflict at reflective edges.",
            {
                "sigma_from_multiscale_gradient": sigma_scale,
                "sigma_from_local_gradient_window": sigma_profile,
                "estimated_sigma_with_operational_bias": estimated_sigma,
                "difference": difference,
                "tolerance": consistency_tolerance,
            },
        )

    scale_multiplier = float(config.get("sigma_scale", 1.0))
    sigma_override = config.get("sigma_override")
    if sigma_override is not None:
        sigma = float(sigma_override)
        sigma_source = "override"
    else:
        sigma = estimated_sigma * scale_multiplier
        sigma_source = "estimated"
    sigma_min = float(config.get("sigma_min", 0.55))
    sigma_max = float(config.get("sigma_max", 1.70))
    if not (sigma_min <= sigma <= sigma_max):
        raise BusinessError(
            E_DECONV_PARAMS_OUT_OF_RANGE,
            "Estimated or overridden deconvolution sigma is outside business bounds.",
            {"sigma": sigma, "sigma_min": sigma_min, "sigma_max": sigma_max},
        )

    iterations_override = config.get("iterations_override")
    if iterations_override is not None:
        iterations = int(iterations_override)
    else:
        iterations = int(
            round(
                float(config.get("iteration_base", 9.0))
                + float(config.get("iteration_sigma_gain", 13.0)) * sigma
                + float(config.get("iterations_extra", 0.0))
            )
        )
    iteration_min = int(config.get("iterations_min", 5))
    iteration_max = int(config.get("iterations_max", 40))
    if not (iteration_min <= iterations <= iteration_max):
        raise BusinessError(
            E_DECONV_PARAMS_OUT_OF_RANGE,
            "Deconvolution iteration count is outside business bounds.",
            {
                "iterations": iterations,
                "iterations_min": iteration_min,
                "iterations_max": iteration_max,
            },
        )

    relaxation = float(config.get("relaxation", 0.95))
    if not (0.5 <= relaxation <= 1.0):
        raise BusinessError(
            E_DECONV_PARAMS_OUT_OF_RANGE,
            "Deconvolution relaxation is outside business bounds.",
            {"relaxation": relaxation},
        )
    parameters = {
        "method": "richardson_lucy",
        "psf": "isotropic_gaussian",
        "sigma": sigma,
        "iterations": iterations,
        "relaxation": relaxation,
        "epsilon": float(config.get("epsilon", 1e-5)),
        "sigma_source": sigma_source,
        "sigma_multiplier": scale_multiplier,
    }
    diagnostics = {
        "highlight_edge_pixels": edge_count,
        "multi_scale_ratio": ratio,
        "sigma_from_multiscale_gradient_raw": sigma_scale_raw,
        "sigma_from_local_gradient_window_raw": ball_diagnostics[
            "ball_edge_width_sigma_raw"
        ],
        "sigma_from_multiscale_gradient": sigma_scale,
        "sigma_from_local_gradient_window": sigma_profile,
        "estimated_sigma_with_operational_bias": estimated_sigma,
        "sigma_consistency_difference": difference,
        "sigma_consistency_tolerance": consistency_tolerance,
        "profile_edge_count": ball_diagnostics["ball_edge_profile_samples"],
        "ball_count": ball_diagnostics["ball_count"],
        "ball_candidate_count": ball_diagnostics["ball_candidate_count"],
        "ball_details": ball_diagnostics["ball_details"],
        "gradient_window_size": 9,
        "highlight_percentile": bright_threshold,
        "edge_conflict_check_pass": bool(difference <= consistency_tolerance),
    }
    return DeconvolutionEstimate(parameters=parameters, diagnostics=diagnostics)


def execute_deconvolution(
    image: np.ndarray, parameters: dict[str, Any]
) -> np.ndarray:
    required = {"sigma", "iterations", "relaxation", "epsilon"}
    missing = required.difference(parameters)
    if missing:
        raise BusinessError(
            E_DECONV_PARAMS_OUT_OF_RANGE,
            "Deconvolution parameters are incomplete.",
            {"missing": sorted(missing)},
        )
    return richardson_lucy_deconvolve(
        image,
        sigma=float(parameters["sigma"]),
        iterations=int(parameters["iterations"]),
        relaxation=float(parameters["relaxation"]),
        epsilon=float(parameters["epsilon"]),
    )


def evaluate_reference_restoration(
    before: np.ndarray,
    after: np.ndarray,
    reference: np.ndarray,
    contour_band: np.ndarray,
    config: dict[str, Any],
) -> dict[str, Any]:
    band = np.asarray(contour_band, dtype=bool)
    halo = dilate_binary(band, int(config.get("ghost_halo_radius", 2))) & ~band
    before_gradient = gradient_magnitude(before)
    after_gradient = gradient_magnitude(after)
    reference_gradient = gradient_magnitude(reference)
    sharpness_before = percentile_or_nan(before_gradient[band], 95.0)
    sharpness_after = percentile_or_nan(after_gradient[band], 95.0)
    sharpness_reference = percentile_or_nan(reference_gradient[band], 95.0)
    reference_ratio = sharpness_after / max(sharpness_reference, 1e-12)
    gain_ratio = sharpness_after / max(sharpness_before, 1e-12)
    before_error = percentile_or_nan(np.abs(before - reference)[halo], 90.0)
    after_error = percentile_or_nan(np.abs(after - reference)[halo], 90.0)
    ghost_ratio = after_error / max(before_error, 1e-12)
    metrics = {
        "edge_sharpness_before": sharpness_before,
        "edge_sharpness_after": sharpness_after,
        "edge_sharpness_reference": sharpness_reference,
        "sharpness_gain_ratio": gain_ratio,
        "sharpness_to_reference_ratio": reference_ratio,
        "halo_error_before": before_error,
        "halo_error_after": after_error,
        "ghost_halo_ratio": ghost_ratio,
        "sharpness_gain_floor": float(config.get("sharpness_gain_floor", 1.02)),
        "sharpness_reference_floor": float(
            config.get("sharpness_reference_floor", 0.80)
        ),
        "sharpness_reference_ceiling": float(
            config.get("sharpness_reference_ceiling", 1.60)
        ),
        "ghost_ratio_limit": float(config.get("ghost_ratio_limit", 1.80)),
        "maximum_halo_error_after": float(
            config.get("maximum_halo_error_after", 0.075)
        ),
    }
    metrics["sharpness_pass"] = bool(
        np.isfinite(gain_ratio)
        and gain_ratio >= metrics["sharpness_gain_floor"]
        and metrics["sharpness_reference_floor"]
        <= reference_ratio
        <= metrics["sharpness_reference_ceiling"]
    )
    metrics["ghost_pass"] = bool(
        np.isfinite(ghost_ratio)
        and ghost_ratio <= metrics["ghost_ratio_limit"]
        and np.isfinite(after_error)
        and after_error <= metrics["maximum_halo_error_after"]
    )
    metrics["pass"] = bool(metrics["sharpness_pass"] and metrics["ghost_pass"])
    return metrics

