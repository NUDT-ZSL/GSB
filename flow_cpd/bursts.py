"""Detect short isolated excursions (bursts) on robust z residuals.

Bursts are handled separately from regime segmentation: a single anomalous
month must not create a spurious change-point, but it still has to be reported
as a burst with its evidence.  Holiday months are excluded because their
spikes are an expected seasonal feature rather than anomalies.
"""

from __future__ import annotations

import numpy as np

from .config import DetectConfig
from .detection import Segment


def detect_bursts(z, months: list[int], segments: list[Segment],
                  config: DetectConfig,
                  holiday_months: set[int] | None = None) -> list[dict]:
    holiday_months = holiday_months or set()
    z = np.asarray(z, dtype=float)
    bursts = []
    n = len(z)
    local_scale = _local_mad(z, radius=12)
    for i in range(n):
        global_z = abs(float(z[i]))
        # Under full-MAD standardisation ordinary noise rarely exceeds the
        # global bar, while injected single-month bursts clear it.  The local
        # prominence is recorded as supporting evidence for review.
        local_z = global_z / max(local_scale[i], 1e-9)
        neighbour_peak = _neighbour_peak(z, i, radius=6)
        local_prominence = global_z / max(neighbour_peak, 1e-9)
        if global_z < config.burst_min_z:
            continue
        is_holiday = months[i] in holiday_months
        if is_holiday:
            # Expected seasonal spike: record for transparency but do not
            # raise it as an anomalous burst.
            category = "holiday_spike"
        else:
            category = "burst"
        bursts.append({
            "start_month": months[i],
            "end_month": months[i],
            "peak_month": months[i],
            "length": 1,
            "peak_z": round(global_z, 4),
            "mean_abs_z": round(global_z, 4),
            "local_z": round(float(local_z), 4),
            "local_prominence": round(float(local_prominence), 4),
            "local_mad_z": round(float(local_scale[i]), 4),
            "is_holiday": is_holiday,
            "category": category,
            "evidence": {
                "global_bar": config.burst_min_z,
                "local_prominence": round(float(local_prominence), 4),
                "metric": "global robust z (full MAD)",
                "local_window_radius": 12,
                "month": months[i],
            },
        })
    return bursts


def _neighbour_peak(z: np.ndarray, index: int, radius: int) -> float:
    lo = max(0, index - radius)
    hi = min(len(z), index + radius + 1)
    window = np.abs(np.concatenate((
        np.asarray(z[lo:index], dtype=float),
        np.asarray(z[index + 1:hi], dtype=float))))
    if window.size == 0:
        return 1e-9
    return float(np.max(window))


def _local_mad(z: np.ndarray, radius: int) -> np.ndarray:
    n = len(z)
    out = np.ones(n, dtype=float)
    for i in range(n):
        lo = max(0, i - radius)
        hi = min(n, i + radius + 1)
        window = np.asarray(z[lo:hi], dtype=float)
        med = np.median(window)
        mad = np.median(np.abs(window - med)) * 1.4826
        out[i] = mad if mad > 0 else max(np.std(window), 1e-6)
    return out
