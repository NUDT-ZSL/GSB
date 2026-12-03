"""Audible-distortion metrics and comparison helpers."""

from __future__ import annotations

import numpy as np


def evaluate_distortion(
    noise_linear_spl: np.ndarray,
    threshold_linear_spl: np.ndarray,
    band_bin_counts: np.ndarray | None = None,
) -> dict[str, np.ndarray | float]:
    """Compare quantisation noise with masking thresholds.

    ``audible_distortion_ratio`` is the fraction of total quantisation-noise
    energy that exceeds the masking threshold.  The perceptual score is the
    threshold-energy-weighted mean positive excess in dB.
    """

    noise = np.asarray(noise_linear_spl, dtype=np.float64)
    threshold = np.asarray(threshold_linear_spl, dtype=np.float64)
    excess_linear = np.maximum(0.0, noise - threshold)
    over_threshold = noise > threshold * (1.0 + 1e-12)
    excess_db = 10.0 * np.log10(
        np.maximum(noise, 1e-300) / np.maximum(threshold, 1e-300)
    )
    excess_db = np.where(over_threshold, excess_db, 0.0)
    total_noise = noise.sum(axis=1)
    audible_fraction = np.divide(
        excess_linear.sum(axis=1),
        total_noise,
        out=np.zeros_like(total_noise),
        where=total_noise > 0.0,
    )
    threshold_weights = np.divide(
        threshold,
        threshold.sum(axis=1, keepdims=True),
        out=np.zeros_like(threshold),
        where=threshold.sum(axis=1, keepdims=True) > 0.0,
    )
    perceptual_score = np.sum(threshold_weights * excess_db, axis=1)
    over_count = over_threshold.sum(axis=1)
    frame_score = perceptual_score
    total_score = float(perceptual_score.sum())
    total_audible_ratio = float(
        excess_linear.sum() / max(float(total_noise.sum()), 1e-300)
    )
    audible_band_count = int(over_threshold.sum())
    total_bands = int(over_threshold.size)
    frame_audible_ratio = audible_fraction
    frame_excess = excess_linear.sum(axis=1)
    worst_flat = int(np.argmax(excess_db)) if excess_db.size else 0
    worst_frame, worst_band = np.unravel_index(worst_flat, excess_db.shape)

    return {
        "over_threshold": over_threshold,
        "excess_linear": excess_linear,
        "excess_db": excess_db,
        "frame_audible_ratio": frame_audible_ratio,
        "frame_perceptual_score": frame_score,
        "frame_over_threshold_count": over_count,
        "audible_distortion_ratio": total_audible_ratio,
        "perceptual_distortion_score": total_score,
        "audible_band_count": audible_band_count,
        "total_band_count": total_bands,
        "worst_frame": int(worst_frame),
        "worst_band": int(worst_band),
        "worst_excess_db": float(excess_db[worst_frame, worst_band]),
    }

