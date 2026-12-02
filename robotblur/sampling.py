"""Adaptive per-pixel temporal sample allocation."""

from __future__ import annotations

import numpy as np


def adaptive_counts(path_length_px: np.ndarray, step_px: float,
                    max_samples: int) -> np.ndarray:
    """Choose sample counts so adjacent samples move at most ``step_px``.

    ``n = ceil(path / step)`` clamped to ``[1, max_samples]``.  Pixels with
    zero (or sub-step) motion get exactly one sample at the frame midpoint,
    which is the original keyframe time.
    """
    length = np.asarray(path_length_px, dtype=np.float64)
    counts = np.ceil(length / float(step_px)).astype(np.int64)
    counts = np.clip(counts, 1, int(max_samples))
    return counts.astype(np.int32)


def plan_fingerprint(counts: np.ndarray, exposure: float) -> np.ndarray:
    """Stable per-pixel fingerprint of the sampling plan.

    Single-sample pixels are invariant to the exposure duration (their only
    sample sits at the frame centre with unit cone weight), so the exposure
    bits are only mixed in for multi-sample pixels.
    """
    n64 = np.asarray(counts, dtype=np.uint64)
    effective_t = np.where(np.asarray(counts) > 1, float(exposure), 0.0)
    exp_bits = np.float64(effective_t).view(np.uint64)
    return (n64 * np.uint64(0x9E3779B97F4A7C15)
            ^ (exp_bits * np.uint64(0xBF58476D1CE4E5B9))).astype(np.uint64)


def sampling_distribution(counts: np.ndarray, max_samples: int) -> dict:
    values, frequencies = np.unique(np.asarray(counts), return_counts=True)
    histogram = {str(int(n)): int(c) for n, c in zip(values, frequencies)}
    total = int(counts.size)
    return {
        "histogram_by_count": histogram,
        "total_pixels": total,
        "counts_min": int(counts.min()),
        "counts_max": int(counts.max()),
        "counts_mean": round(float(counts.mean()), 4),
        "single_sample_pixels": int((counts == 1).sum()),
        "multi_sample_pixels": int((counts > 1).sum()),
        "at_cap_pixels": int((counts >= int(max_samples)).sum()),
        "max_samples_cap": int(max_samples),
    }


def achieved_step_px(path_length_px: np.ndarray, counts: np.ndarray) -> np.ndarray:
    """Average pixel displacement per temporal cell for each pixel."""
    return np.asarray(path_length_px, dtype=np.float64) / np.maximum(
        np.asarray(counts, dtype=np.float64), 1.0)


def under_sampled_mask(path_length_px: np.ndarray, counts: np.ndarray,
                       step_px: float) -> np.ndarray:
    """Pixels whose cap prevents the per-step displacement target."""
    return achieved_step_px(path_length_px, counts) > float(step_px) + 1e-9
