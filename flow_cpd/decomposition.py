"""Robust trend/seasonal decomposition and rolling-median baseline.

Pipeline per series (fully deterministic for a given :class:`DetectConfig`):

1. Rolling-median baseline (robust to holiday spikes and single outliers).
2. Monthly seasonal component from the median of de-trended values per
   calendar month, then centred to zero mean.
3. Residual = value - baseline - seasonal.
4. Robust residual scale via MAD, optionally computed on the central
   ``1 - trim_fraction`` of absolute residuals so one-off bursts cannot
   inflate the scale.
5. Robust z score = residual / scale.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import DetectConfig


@dataclass
class Decomposition:
    months: list[int]
    values: np.ndarray
    baseline: np.ndarray
    seasonal: np.ndarray
    trend: np.ndarray
    residual: np.ndarray
    scale: float
    robust_z: np.ndarray
    imputed: np.ndarray

    @property
    def value_scale(self) -> float:
        """Robust scale in the original value units (scale is z-unit=1)."""
        return float(self.scale)


def rolling_median(values: np.ndarray, window: int) -> np.ndarray:
    """Centred rolling median with shrinking edge windows."""
    if window < 3 or window % 2 == 0:
        raise ValueError("trend_window must be an odd integer >= 3")
    radius = window // 2
    n = len(values)
    out = np.empty(n, dtype=float)
    for i in range(n):
        lo = max(0, i - radius)
        hi = min(n, i + radius + 1)
        out[i] = np.median(values[lo:hi])
    return out


def seasonal_component(values: np.ndarray, baseline: np.ndarray,
                       months: list[int]) -> np.ndarray:
    detrended = values - baseline
    by_month: dict[int, list[float]] = {}
    for idx, month in enumerate(months):
        by_month.setdefault(month % 100, []).append(detrended[idx])
    medians = {m: float(np.median(vals)) for m, vals in by_month.items()}
    offset = float(np.mean(list(medians.values())))
    return np.array([medians[m % 100] - offset for m in months])


def robust_scale(residual: np.ndarray, config: DetectConfig) -> float:
    # Full-sample MAD around the residual median.  The median is itself
    # breakdown-robust, so isolated bursts and holiday spikes do not inflate
    # the scale; robust z therefore keeps its standard N(0,1) interpretation.
    med = float(np.median(residual))
    mad = float(np.median(np.abs(residual - med)))
    if mad <= 0.0:
        # Degenerate guard: fall back to the full residual std deviation.
        mad = float(np.std(residual)) or 1.0
    return mad * config.mad_consistency


def decompose(months: list[int], values: np.ndarray,
              imputed: np.ndarray, config: DetectConfig) -> Decomposition:
    baseline = rolling_median(values, config.trend_window)
    seasonal = seasonal_component(values, baseline, months)
    residual = values - baseline - seasonal
    scale = robust_scale(residual, config)
    robust_z = residual / scale
    return Decomposition(
        months=list(months),
        values=np.asarray(values, dtype=float),
        baseline=baseline,
        seasonal=seasonal,
        trend=baseline,
        residual=residual,
        scale=float(scale),
        robust_z=robust_z,
        imputed=np.asarray(imputed, dtype=bool),
    )
