"""Style measurement and projection that never mutates the raw decode."""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np
from PIL import Image

from .image_utils import (
    circular_hue_distance,
    dominant_tone,
    grain_estimate,
    hsv_to_rgb,
    luminance,
    rgb_to_hsv,
)


def measure_style(image: Image.Image, style_config: dict[str, Any]) -> dict[str, Any]:
    array = np.asarray(image.convert("RGB"), dtype=np.uint8)
    tone = dominant_tone(array)
    target_hue = float(style_config["target_hue_deg"])
    target_rgb = [int(value) for value in style_config["target_rgb"]]
    tolerance = float(style_config["hue_tolerance_deg"])
    hue_distance = (
        circular_hue_distance(tone["hue_deg"], target_hue)
        if tone["hue_deg"] is not None
        else None
    )
    hue_in_range = hue_distance is not None and hue_distance <= tolerance

    luminance_values = luminance(array)
    lower, upper = [float(value) for value in style_config["luminance_range"]]
    percentile_low, percentile_high = style_config["luminance_percentiles"]
    low_value, high_value = np.percentile(
        luminance_values, [float(percentile_low), float(percentile_high)]
    )
    percentile_in_range = bool(low_value >= lower and high_value <= upper)
    pixel_in_range = bool(
        luminance_values.min() >= lower - 1e-6
        and luminance_values.max() <= upper + 1e-6
    )
    grain = grain_estimate(array)
    grain_target = float(style_config["grain_intensity"])
    grain_tolerance = float(style_config["grain_tolerance"])
    grain_in_range = abs(grain - grain_target) <= grain_tolerance
    return {
        "main_tone": {
            "hue_deg": tone["hue_deg"],
            "rgb": tone["rgb"],
            "target_rgb": target_rgb,
            "target_hue_deg": target_hue,
            "hue_distance_deg": round(float(hue_distance), 4) if hue_distance is not None else None,
            "hue_tolerance_deg": tolerance,
            "in_range": bool(hue_in_range),
        },
        "luminance": {
            "configured_range": [lower, upper],
            "percentiles": [float(percentile_low), float(percentile_high)],
            "observed_percentile_range": [
                round(float(low_value), 6),
                round(float(high_value), 6),
            ],
            "min": round(float(luminance_values.min()), 6),
            "max": round(float(luminance_values.max()), 6),
            "mean": round(float(luminance_values.mean()), 6),
            "percentile_range_in_range": percentile_in_range,
            "in_range": pixel_in_range,
        },
        "grain": {
            "observed": grain,
            "target": grain_target,
            "tolerance": grain_tolerance,
            "in_range": bool(grain_in_range),
        },
        "all_constraints_in_range": bool(
            hue_in_range and pixel_in_range and grain_in_range
        ),
    }


def _luminance_projection(
    array: np.ndarray,
    style_config: dict[str, Any],
) -> tuple[np.ndarray, float]:
    lower, upper = [float(value) for value in style_config["luminance_range"]]
    span_margin = 0.025 * max(upper - lower, 1e-6)
    target_lower = lower + span_margin
    target_upper = upper - span_margin
    percentile_low, percentile_high = style_config["luminance_percentiles"]
    values = array.astype(np.float64)
    projected = (
        np.clip(values / 255.0, 0.0, 1.0)
        if float(values.max()) > 1.5
        else np.clip(values, 0.0, 1.0)
    )
    accumulated_scale = 1.0
    for _ in range(4):
        lum = luminance(projected)
        low_value, high_value = np.percentile(
            lum, [float(percentile_low), float(percentile_high)]
        )
        pixel_min = float(lum.min())
        pixel_max = float(lum.max())
        if (
            pixel_min >= target_lower - 1e-6
            and pixel_max <= target_upper + 1e-6
        ):
            break
        span = max(float(high_value - low_value), 1e-6)
        desired_span = max(target_upper - target_lower, 1e-6)
        mapped_luminance = target_lower + desired_span * (
            lum - float(low_value)
        ) / span
        mapped_luminance = np.clip(
            mapped_luminance, target_lower, target_upper
        )
        delta = mapped_luminance - lum
        projected = projected + delta[..., None]
        mean_luminance = max(float(lum.mean()), 1e-6)
        accumulated_scale *= float(mapped_luminance.mean()) / mean_luminance
        projected = np.clip(projected, 0.0, 1.0)
    return projected, round(float(accumulated_scale), 8)


def _hue_projection(
    array: np.ndarray,
    style_config: dict[str, Any],
) -> tuple[np.ndarray, float]:
    tone = dominant_tone(
        np.uint8(np.clip(np.round(array * 255.0), 0, 255))
    )
    if tone["hue_deg"] is None:
        return array, 0.0
    target_hue = float(style_config["target_hue_deg"])
    current_hue = float(tone["hue_deg"])
    difference = (target_hue - current_hue + 180.0) % 360.0 - 180.0
    if abs(difference) <= float(style_config["hue_tolerance_deg"]):
        return array, 0.0
    strength = float(style_config["projection_strength"])
    shift = difference * strength
    hsv = rgb_to_hsv(
        np.uint8(np.clip(np.round(array * 255.0), 0, 255))
    )
    hsv[..., 0] = np.mod(hsv[..., 0] + shift, 360.0)
    converted = hsv_to_rgb(hsv)
    return np.clip(converted, 0.0, 1.0), round(float(shift), 8)


def project_style(
    raw_image: Image.Image,
    shot_seed: int,
    style_config: dict[str, Any],
) -> tuple[Image.Image, dict[str, Any]]:
    raw_array = np.asarray(raw_image.convert("RGB"), dtype=np.uint8)
    raw_metrics = measure_style(raw_image, style_config)
    array = raw_array.astype(np.float64) / 255.0

    array, hue_shift = _hue_projection(array, style_config)
    array, luminance_scale = _luminance_projection(array, style_config)

    grain_target = float(style_config["grain_intensity"])
    pre_grain_array = np.uint8(np.clip(np.round(array * 255.0), 0, 255))
    grain_before = grain_estimate(pre_grain_array)
    residual_target = max(grain_target**2 - grain_before**2, 0.0) ** 0.5
    grain_sigma = min(0.12, residual_target / 0.58) if residual_target > 0 else 0.0
    if grain_sigma > 0:
        noise_rng = np.random.RandomState(shot_seed ^ 0xC0FFEE)
        noise = noise_rng.normal(0.0, grain_sigma, array.shape)
        array = np.clip(array + noise, 0.0, 1.0)

    for _ in range(2):
        check = measure_style(
            Image.fromarray(np.uint8(np.clip(np.round(array * 255.0), 0, 255))),
            style_config,
        )
        if check["luminance"]["in_range"] and check["main_tone"]["in_range"]:
            break
        if not check["main_tone"]["in_range"]:
            array, additional_hue_shift = _hue_projection(array, style_config)
            hue_shift += additional_hue_shift
        if not check["luminance"]["in_range"]:
            array, additional_scale = _luminance_projection(array, style_config)
            luminance_scale *= additional_scale

    projected_image = Image.fromarray(
        np.uint8(np.clip(np.round(array * 255.0), 0, 255))
    ).convert("RGB")
    projected_metrics = measure_style(projected_image, style_config)
    corrected = bool(
        abs(hue_shift) > 1e-6
        or abs(luminance_scale - 1.0) > 1e-6
        or grain_sigma > 1e-6
    )
    correction = {
        "applied": corrected,
        "hue_shift_deg": round(float(hue_shift), 6),
        "luminance_scale": round(float(luminance_scale), 8),
        "grain_sigma": round(float(grain_sigma), 8),
        "raw_copy_preserved": True,
    }
    report = {
        "constraints": {
            "target_rgb": [int(value) for value in style_config["target_rgb"]],
            "target_hue_deg": float(style_config["target_hue_deg"]),
            "hue_tolerance_deg": float(style_config["hue_tolerance_deg"]),
            "luminance_range": [float(value) for value in style_config["luminance_range"]],
            "grain_intensity": grain_target,
            "grain_tolerance": float(style_config["grain_tolerance"]),
        },
        "raw": raw_metrics,
        "projected": projected_metrics,
        "deviation": {
            "hue_before_deg": raw_metrics["main_tone"]["hue_distance_deg"],
            "hue_after_deg": projected_metrics["main_tone"]["hue_distance_deg"],
            "luminance_before_in_range": raw_metrics["luminance"]["in_range"],
            "luminance_after_in_range": projected_metrics["luminance"]["in_range"],
            "main_tone_before_rgb": raw_metrics["main_tone"]["rgb"],
            "main_tone_after_rgb": projected_metrics["main_tone"]["rgb"],
        },
        "correction": correction,
        "in_constraints": projected_metrics["all_constraints_in_range"],
    }
    return projected_image, report


def pixel_sha256(image: Image.Image) -> str:
    array = np.asarray(image.convert("RGB"), dtype=np.uint8)
    return hashlib.sha256(array.tobytes()).hexdigest()
