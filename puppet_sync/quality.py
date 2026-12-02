"""Pixel-difference, PSNR, SSIM, and threshold-cause classification."""

from __future__ import annotations
from typing import Any

import numpy as np

from .motion import box_filter_mean


def ssim_channel(reference: np.ndarray, candidate: np.ndarray) -> float:
    x = reference.astype(np.float64)
    y = candidate.astype(np.float64)
    window = 7
    mu_x = box_filter_mean(x, window)
    mu_y = box_filter_mean(y, window)
    sigma_x2 = np.maximum(box_filter_mean(x * x, window) - mu_x * mu_x, 0.0)
    sigma_y2 = np.maximum(box_filter_mean(y * y, window) - mu_y * mu_y, 0.0)
    sigma_xy = box_filter_mean(x * y, window) - mu_x * mu_y
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    numerator = (2.0 * mu_x * mu_y + c1) * (2.0 * sigma_xy + c2)
    denominator = (mu_x * mu_x + mu_y * mu_y + c1) * (sigma_x2 + sigma_y2 + c2)
    ssim_map = numerator / np.maximum(denominator, 1e-12)
    return float(np.clip(ssim_map, 0.0, 1.0).mean())


def compute_quality(candidate: np.ndarray, truth: np.ndarray) -> dict[str, float | int]:
    if candidate.shape != truth.shape:
        raise ValueError(f"quality shape mismatch: {candidate.shape} != {truth.shape}")
    candidate_i = candidate.astype(np.int16)
    truth_i = truth.astype(np.int16)
    difference = candidate_i - truth_i
    mse = float(np.mean(difference.astype(np.float64) ** 2))
    mae = float(np.mean(np.abs(difference)))
    max_abs = int(np.max(np.abs(difference)))
    psnr = float("inf") if mse <= 1e-12 else float(10.0 * np.log10((255.0**2) / mse))
    ssim_values = [
        ssim_channel(truth[..., channel], candidate[..., channel])
        for channel in range(candidate.shape[2])
    ]
    abs_diff_map = np.abs(difference).astype(np.uint8)
    return {
        "mse": mse,
        "mae": mae,
        "max_abs_diff": max_abs,
        "psnr_db": psnr,
        "ssim": float(np.mean(ssim_values)),
        "ssim_per_channel": ssim_values,
        "abs_diff_map": abs_diff_map,
    }


def classify_quality(quality: dict[str, Any], motion_stats: dict[str, Any], policies: dict[str, float]) -> dict[str, Any]:
    min_psnr = float(policies["min_psnr_db"])
    min_ssim = float(policies["min_ssim"])
    max_occlusion = float(policies["max_occlusion_ratio"])
    max_me_failure = float(policies["max_me_failure_ratio"])
    consistency_limit = float(policies["consistency_tolerance_px"])

    quality_ok = bool(quality["psnr_db"] >= min_psnr and quality["ssim"] >= min_ssim)
    me_failed = bool(
        motion_stats["me_failure_ratio"] > max_me_failure
        or motion_stats["mean_consistency_error_px"] > consistency_limit
    )
    occlusion_too_large = bool(motion_stats["occlusion_pixel_ratio"] > max_occlusion)

    causes: list[str] = []
    if not quality_ok:
        if me_failed:
            causes.append("motion_estimation_failed")
        if occlusion_too_large:
            causes.append("occlusion_too_large")
        if not causes:
            causes.append("quality_metric_below_limits")

    if me_failed and occlusion_too_large and not quality_ok:
        primary = "motion_and_occlusion"
    elif me_failed and not quality_ok:
        primary = "motion_estimation_failed"
    elif occlusion_too_large and not quality_ok:
        primary = "occlusion_too_large"
    elif not quality_ok:
        primary = "quality_metric_below_limits"
    else:
        primary = "none"

    return {
        "quality_ok": quality_ok,
        "below_quality_limit": not quality_ok,
        "me_failed_flag": me_failed,
        "occlusion_exceeded_flag": occlusion_too_large,
        "cause_codes": causes,
        "primary_cause": primary,
        "thresholds": {
            "min_psnr_db": min_psnr,
            "min_ssim": min_ssim,
            "max_occlusion_ratio": max_occlusion,
            "max_me_failure_ratio": max_me_failure,
            "consistency_tolerance_px": consistency_limit,
        },
    }
