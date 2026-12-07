"""Classify detected segments into drift / burst / shift / undecided.

Two views of each segment are combined:

* the rolling-median **baseline** reveals gradual drift (the rolling median
  follows slow changes, so its slope is the drift signal even though the
  residual looks flat);
* the robust-z **residual** reveals bursts, level shifts and variance change.

All magnitude/duration evidence is recorded on the segment.  Evidence inside
the configured ambiguous band yields ``undecided`` rather than a forced label.
"""

from __future__ import annotations

import numpy as np

from .config import DetectConfig
from .detection import Segment


def classify(segments: list[Segment], z: np.ndarray,
             baseline: np.ndarray, values: np.ndarray,
             value_scale: float,
             config: DetectConfig, holiday_months: set[int] | None = None,
             months: list[int] | None = None) -> list[Segment]:
    holiday_months = holiday_months or set()
    residual_scale = _global_sd(z)
    value_sd = float(np.std(values)) or 1.0

    for seg in segments:
        piece = z[seg.start_idx:seg.end_idx]
        base_piece = baseline[seg.start_idx:seg.end_idx]
        abs_mean = abs(seg.mean_z)
        abs_slope = abs(seg.slope_z)
        excursion = float(np.max(np.abs(piece)))
        holiday_fraction = _holiday_fraction(seg, months, holiday_months)
        # Baseline slope expressed in residual-scale units per month.  Use the
        # median of local window slopes so a drift embedded in a longer
        # segment is not diluted by the surrounding flat months.
        if len(base_piece) >= 2:
            fit_slope = float(np.polyfit(
                np.arange(len(base_piece)), base_piece, 1)[0])
        else:
            fit_slope = 0.0
        # Robust Theil-Sen median pairwise slope: insensitive to the jitter a
        # rolling median picks up inside high-variance regimes.
        base_slope = _median_pairwise_slope(base_piece)
        # Scan one-year sub-windows (they span seasonal cycles).  A drift is
        # recognised when a sustained run of sub-windows shares one direction,
        # even if the detected segment also contains flat or high-variance
        # months that would dilute a single whole-segment fit.
        window = min(12, max(2, len(base_piece) - 1))
        local_slopes = [
            (base_piece[i + window] - base_piece[i]) / window
            for i in range(len(base_piece) - window)]
        if local_slopes:
            arr = np.asarray(local_slopes, dtype=float)
            local_slope = abs(_median_pairwise_slope(
                base_piece)) or float(np.median(np.abs(arr)))
            signed = np.sign(arr)
            pos_fraction = float(np.mean(signed > 0))
            neg_fraction = float(np.mean(signed < 0))
            agreement = max(pos_fraction, neg_fraction)
            drift_run_fraction = agreement
            # Fraction of windows whose slope is itself strong enough to
            # count as drift movement.  A gradual drift keeps most windows
            # above the bar; a level shift only crosses it during the brief
            # transition around the jump.
            strong = np.abs(arr) / max(value_scale, 1e-9)
            active_fraction = float(np.mean(
                strong >= config.drift_min_slope * 0.7))
        else:
            local_slope = abs(fit_slope)
            agreement = 1.0
            drift_run_fraction = 1.0
            active_fraction = 1.0
        # Monotonicity: net displacement divided by total path length.
        path = float(np.sum(np.abs(np.diff(base_piece))))
        monotonicity = (abs(base_piece[-1] - base_piece[0]) / path
                        if path > 0 else 0.0)
        drift_slope_z = abs(local_slope) / max(value_scale, 1e-9)
        # Net baseline displacement in residual-scale (z) units.  A true drift
        # accumulates a sizeable one-way displacement; a level shift only shows
        # a short transition with little net change across a long segment.
        net_displacement_z = (
            abs(base_piece[-1] - base_piece[0]) / max(value_scale, 1e-9))
        baseline_run = abs(base_piece[-1] - base_piece[0]) / value_sd
        variance_gain = max(0.0, seg.sd_z - residual_scale)

        evidence = {
            "mean_abs_z": round(abs_mean, 4),
            "max_abs_z": round(excursion, 4),
            "sd_z": round(seg.sd_z, 4),
            "slope_abs_z_per_month": round(abs_slope, 4),
            "baseline_slope_value_per_month": round(base_slope, 4),
            "drift_slope_z_per_month": round(drift_slope_z, 4),
            "drift_direction_agreement": round(agreement, 3),
            "drift_run_fraction": round(drift_run_fraction, 3),
            "drift_active_window_fraction": round(active_fraction, 3),
            "baseline_monotonicity": round(monotonicity, 3),
            "baseline_run_in_value_sd": round(baseline_run, 4),
            "net_displacement_z": round(net_displacement_z, 4),
            "duration_months": seg.length,
            "holiday_fraction": round(holiday_fraction, 3),
            "residual_scale_z": round(residual_scale, 4),
            "variance_gain_z": round(variance_gain, 4),
        }

        # Gradual drift: persistent baseline slope over a long window with
        # meaningful cumulative movement.  Residual excursions do not veto
        # drift because holiday spikes can coexist with a slow drift.
        is_drift = (
            drift_slope_z >= config.drift_min_slope
            and seg.length >= config.drift_min_duration
            and net_displacement_z >= 1.0
            and active_fraction >= 0.6
            and (agreement >= 0.7 or monotonicity >= 0.45)
            and (net_displacement_z / seg.length)
            >= config.drift_min_slope * 0.5)
        # Variance-only regime: mean nearly constant but spread clearly wider.
        is_variance = (variance_gain >= 0.6 and abs_mean < config.ambiguous_low_z)
        # Burst: short strong excursion that is not holiday-driven.
        is_burst = (
            excursion >= config.burst_min_z
            and seg.length <= config.outlier_guard_len + 1
            and holiday_fraction < 0.5)

        if is_drift:
            category = "drift"
        elif is_burst:
            category = "burst"
        elif is_variance:
            category = "variance_shift"
        elif abs_mean >= config.ambiguous_high_z:
            category = "level_shift"
        elif (abs_mean < config.ambiguous_low_z and variance_gain < 0.35):
            category = "stable"
        else:
            category = "undecided"

        evidence["thresholds"] = {
            "burst_min_z": config.burst_min_z,
            "drift_min_slope": config.drift_min_slope,
            "drift_min_duration": config.drift_min_duration,
            "ambiguous_low_z": config.ambiguous_low_z,
            "ambiguous_high_z": config.ambiguous_high_z,
        }
        seg.category = category
        seg.anomaly_score = _score(
            category, abs_mean, excursion, drift_slope_z, seg.length,
            seg.sd_z, residual_scale, baseline_run, config)
        seg.classification_evidence = evidence
    return segments


def _global_sd(z: np.ndarray) -> float:
    med = np.median(z)
    mad = np.median(np.abs(z - med)) * 1.4826
    return float(mad if mad > 0 else np.std(z))


def _median_pairwise_slope(series: np.ndarray) -> float:
    """Theil-Sen median slope over all ordered pairs (per-index step)."""
    n = len(series)
    if n < 2:
        return 0.0
    idx = np.arange(n)
    slopes = []
    for i in range(n):
        for j in range(i + 1, n):
            slopes.append((series[j] - series[i]) / (idx[j] - idx[i]))
    return float(np.median(slopes))


def _holiday_fraction(seg: Segment, months, holiday_months) -> float:
    if not months or not holiday_months:
        return 0.0
    inside = [months[i] in holiday_months
              for i in range(seg.start_idx, seg.end_idx)]
    return sum(inside) / len(inside)


def _score(category, abs_mean, excursion, abs_slope, duration,
           sd_z, residual_scale, baseline_run, config: DetectConfig) -> float:
    """Blend mean excursion, slope and variance change into a 0..~3 score."""
    variance_gain = max(0.0, sd_z - residual_scale)
    drift_component = min(1.5, baseline_run)
    if category == "drift":
        raw = 0.7 * drift_component + 0.3 * abs_mean
    elif category == "burst":
        raw = excursion
    elif category == "variance_shift":
        raw = 0.8 * variance_gain + 0.2 * abs_mean
    elif category == "level_shift":
        raw = 0.7 * abs_mean + 0.3 * variance_gain
    elif category == "undecided":
        raw = 0.5 * abs_mean + 0.5 * variance_gain
    else:
        raw = 0.3 * abs_mean + 0.2 * variance_gain
    return float(min(3.0, max(0.0, raw)))
