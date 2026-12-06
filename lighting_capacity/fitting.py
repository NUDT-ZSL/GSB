"""Piecewise linear/exponential regression and capacity saturation estimation."""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from .constants import DIMENSION_META, DIMENSIONS, ERROR_RATE, LATENCY, METRIC_META
from .utils import format_datetime, parse_datetime, rounded


def _linear_fit(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    if len(x) < 2:
        return float(np.mean(y)) if len(y) else math.nan, 0.0
    design = np.column_stack([np.ones_like(x), x])
    coefficients, *_ = np.linalg.lstsq(design, y, rcond=None)
    return float(coefficients[0]), float(coefficients[1])


def _piecewise_predict(
    x: np.ndarray,
    knee: float,
    intercept: float,
    slope: float,
    amplitude: float,
    tau: float,
) -> np.ndarray:
    left = intercept + slope * x
    right = intercept + slope * knee + amplitude * (
        1.0 - np.exp(-np.maximum(0.0, x - knee) / tau)
    )
    return np.where(x <= knee, left, right)


def _fit_one_knee(
    x: np.ndarray,
    y: np.ndarray,
    knee: float,
    min_pre: int,
    min_post: int,
) -> dict[str, Any] | None:
    pre_mask = x <= knee
    post_mask = x > knee
    if int(pre_mask.sum()) < min_pre or int(post_mask.sum()) < min_post:
        return None

    x_pre = x[pre_mask]
    y_pre = y[pre_mask]
    intercept, slope = _linear_fit(x_pre, y_pre)
    y_knee = intercept + slope * knee

    x_post = x[post_mask]
    y_post = y[post_mask]
    span = float(np.max(x_post) - knee)
    if span <= 0 or not math.isfinite(span):
        return None

    stable_post = x_post - knee
    tau_min = max(span / 40.0, 1e-6)
    tau_max = max(span * 3.0, tau_min * 2)
    tau_grid = np.geomspace(tau_min, tau_max, 48)
    best: dict[str, Any] | None = None
    for tau in tau_grid:
        feature = 1.0 - np.exp(-stable_post / tau)
        denominator = float(np.dot(feature, feature))
        if denominator <= 0:
            continue
        amplitude = float(np.dot(feature, y_post - y_knee) / denominator)
        prediction = y_knee + amplitude * feature
        sse = float(np.sum((y_post - prediction) ** 2))
        if best is None or sse < best["post_sse"]:
            best = {
                "tau": float(tau),
                "amplitude": amplitude,
                "post_sse": sse,
            }
    if best is None or best["amplitude"] <= 0:
        return None

    prediction = _piecewise_predict(
        x, knee, intercept, slope, best["amplitude"], best["tau"]
    )
    residuals = y - prediction
    return {
        "knee": float(knee),
        "linear_intercept": intercept,
        "linear_slope": slope,
        "knee_value": y_knee,
        "exponential_amplitude": best["amplitude"],
        "exponential_tau": best["tau"],
        "exponential_asymptote": y_knee + best["amplitude"],
        "sse": float(np.sum(residuals**2)),
        "pre_count": int(pre_mask.sum()),
        "post_count": int(post_mask.sum()),
    }


def _find_knee(x: np.ndarray, y: np.ndarray, min_pre: int, min_post: int) -> dict[str, Any]:
    x_min = float(np.min(x))
    x_max = float(np.max(x))
    span = x_max - x_min
    low = x_min + 0.22 * span
    high = x_min + 0.93 * span
    grid = np.linspace(low, high, 180)
    best: dict[str, Any] | None = None
    profile: list[dict[str, float]] = []
    for knee in grid:
        candidate = _fit_one_knee(x, y, float(knee), min_pre, min_post)
        if candidate is None:
            continue
        profile.append({"knee": float(knee), "sse": candidate["sse"]})
        if best is None or candidate["sse"] < best["sse"]:
            best = candidate
    if best is None:
        raise ValueError("not enough data on both sides of any candidate knee")
    best["profile"] = profile
    return best


def _profile_confidence_interval(
    profile: Sequence[dict[str, float]],
    best_sse: float,
    sample_count: int,
    knee: float,
) -> tuple[float, float]:
    sigma_squared = best_sse / max(1, sample_count - 5)
    threshold = best_sse + 3.84 * sigma_squared
    accepted = [
        item["knee"]
        for item in profile
        if item["sse"] <= threshold
    ]
    if not accepted:
        accepted = [knee]
    lower = min(min(accepted), knee)
    upper = max(max(accepted), knee)
    minimum_half_width = max(0.015 * knee, 1.0)
    lower = min(lower, knee - minimum_half_width)
    upper = max(upper, knee + minimum_half_width)
    return float(max(0.0, lower)), float(upper)


def _residual_breakpoint(x: np.ndarray, residuals: np.ndarray, min_side: int) -> float:
    """Largest signed residual mean shift along the sorted load axis."""

    order = np.argsort(x)
    xs = x[order]
    rs = residuals[order]
    best_score = -1.0
    best_x = float(xs[len(xs) // 2])
    for index in range(min_side, len(xs) - min_side):
        left = rs[:index]
        right = rs[index:]
        score = abs(float(np.mean(left) - np.mean(right))) * math.sqrt(
            len(left) * len(right) / (len(left) + len(right))
        )
        if score > best_score:
            best_score = score
            best_x = float(0.5 * (xs[index - 1] + xs[index]))
    return best_x


def _slope_breakpoint(x: np.ndarray, y: np.ndarray) -> float:
    """Discrete slope-change estimate from quantile-binned metric medians."""

    if len(x) < 10:
        return float(np.median(x))
    edges = np.quantile(x, np.linspace(0, 1, 13))
    centers: list[float] = []
    medians: list[float] = []
    slopes: list[float] = []
    for left_edge, right_edge in zip(edges[:-1], edges[1:]):
        mask = (x >= left_edge) & (x <= right_edge)
        if int(mask.sum()) < 2:
            continue
        centers.append(float(np.mean(x[mask])))
        medians.append(float(np.median(y[mask])))
    for index in range(1, len(centers)):
        dx = centers[index] - centers[index - 1]
        if dx > 0:
            slopes.append((medians[index] - medians[index - 1]) / dx)
    baseline = float(np.median(slopes[: max(2, len(slopes) // 3)])) if slopes else 0.0
    threshold = baseline + max(1e-9, 0.35 * max(0.0, max(slopes) - baseline))
    for index, slope in enumerate(slopes):
        if slope >= threshold and index > 0:
            return float(0.5 * (centers[index] + centers[index + 1]))
    return float(np.median(x))


def _largest_residual_intervals(
    x: np.ndarray,
    residuals: np.ndarray,
    bins: int,
    top_n: int,
) -> list[dict[str, Any]]:
    if len(x) == 0:
        return []
    edges = np.linspace(float(np.min(x)), float(np.max(x)), bins + 1)
    intervals: list[dict[str, Any]] = []
    for left, right in zip(edges[:-1], edges[1:]):
        mask = (x >= left) & (x <= right if right == edges[-1] else x < right)
        if int(mask.sum()) < 2:
            continue
        values = np.abs(residuals[mask])
        intervals.append(
            {
                "load_min": float(left),
                "load_max": float(right),
                "sample_count": int(mask.sum()),
                "mean_abs_residual": float(np.mean(values)),
                "max_abs_residual": float(np.max(values)),
                "sse": float(np.sum(residuals[mask] ** 2)),
            }
        )
    intervals.sort(key=lambda item: item["mean_abs_residual"], reverse=True)
    return intervals[:top_n]


def fit_curve(
    *,
    dimension: str,
    metric: str,
    x: np.ndarray,
    y: np.ndarray,
    minutes: Sequence[str],
    min_pre: int,
    min_post: int,
    residual_bins: int,
    top_residual_intervals: int,
) -> dict[str, Any]:
    finite = np.isfinite(x) & np.isfinite(y)
    x = np.asarray(x[finite], dtype=float)
    y = np.asarray(y[finite], dtype=float)
    minutes = [minute for minute, keep in zip(minutes, finite.tolist()) if keep]
    if len(x) < min_pre + min_post:
        raise ValueError(f"insufficient samples for {dimension}/{metric}: {len(x)}")

    fit = _find_knee(x, y, min_pre, min_post)
    prediction = _piecewise_predict(
        x,
        fit["knee"],
        fit["linear_intercept"],
        fit["linear_slope"],
        fit["exponential_amplitude"],
        fit["exponential_tau"],
    )
    residuals = y - prediction
    sse = float(np.sum(residuals**2))
    mae = float(np.mean(np.abs(residuals)))
    rmse = float(math.sqrt(sse / len(x)))
    max_abs = float(np.max(np.abs(residuals)))
    total_variance = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 - sse / total_variance if total_variance > 0 else 1.0
    slope_break = _slope_breakpoint(x, y)
    residual_break = _residual_breakpoint(x, residuals, max(min_pre, min_post))
    diagnostics = [fit["knee"]]
    if abs(slope_break - fit["knee"]) <= 0.15 * fit["knee"]:
        diagnostics.append(slope_break)
    if abs(residual_break - fit["knee"]) <= 0.15 * fit["knee"]:
        diagnostics.append(residual_break)
    saturation_estimate = float(np.median(diagnostics))

    ci_low, ci_high = _profile_confidence_interval(
        fit["profile"], fit["sse"], len(x), fit["knee"]
    )
    left_value = fit["linear_intercept"] + fit["linear_slope"] * fit["knee"]
    right_value = left_value
    right_slope_at_knee = (
        fit["exponential_amplitude"] / fit["exponential_tau"]
        if fit["exponential_tau"] > 0
        else math.nan
    )
    residual_intervals = _largest_residual_intervals(
        x, residuals, residual_bins, top_residual_intervals
    )
    for interval in residual_intervals:
        mask = (x >= interval["load_min"]) & (
            x <= interval["load_max"]
            if interval["load_max"] == float(np.max(x))
            else x < interval["load_max"]
        )
        indexes = np.flatnonzero(mask)
        interval["minute_start"] = minutes[int(indexes[0])] if len(indexes) else None
        interval["minute_end"] = minutes[int(indexes[-1])] if len(indexes) else None

    curve_id = f"curve-{dimension}-{metric}".replace("_", "-")
    unit = DIMENSION_META[dimension]["unit"]
    return {
        "curve_id": curve_id,
        "capacity_dimension": dimension,
        "dimension_label_zh": DIMENSION_META[dimension]["label_zh"],
        "x_load_unit": unit,
        "metric": metric,
        "metric_label_zh": METRIC_META[metric]["label_zh"],
        "y_unit": METRIC_META[metric]["unit"],
        "model": "continuous piecewise linear + exponential approach",
        "knee": {
            "fit_primary": rounded(fit["knee"]),
            "slope_change_diagnostic": rounded(slope_break),
            "residual_break_diagnostic": rounded(residual_break),
            "saturation_estimate": rounded(saturation_estimate),
            "confidence_interval_95_profile": [rounded(ci_low), rounded(ci_high)],
        },
        "segments": {
            "linear": {
                "intercept": rounded(fit["linear_intercept"]),
                "slope": rounded(fit["linear_slope"]),
                "domain": {"min": rounded(float(np.min(x))), "max": rounded(fit["knee"])},
            },
            "exponential": {
                "amplitude": rounded(fit["exponential_amplitude"]),
                "tau": rounded(fit["exponential_tau"]),
                "asymptote": rounded(fit["exponential_asymptote"]),
                "domain": {"min": rounded(fit["knee"]), "max": rounded(float(np.max(x)))} ,
            },
        },
        "continuity": {
            "left_value": rounded(left_value),
            "right_value": rounded(right_value),
            "absolute_gap": rounded(abs(left_value - right_value)),
            "left_slope": rounded(fit["linear_slope"]),
            "right_slope_at_knee": rounded(right_slope_at_knee),
        },
        "fit_residuals": {
            "sample_count": len(x),
            "pre_knee_samples": fit["pre_count"],
            "post_knee_samples": fit["post_count"],
            "sse": rounded(sse),
            "rmse": rounded(rmse),
            "mae": rounded(mae),
            "max_abs": rounded(max_abs),
            "r2": rounded(r2),
            "largest_intervals": residual_intervals,
        },
        "fit_confidence": {
            "profile_sse_ratio": rounded(
                (ci_high - ci_low) / max(1.0, saturation_estimate)
            ),
        },
    }


def _dimension_gap_near_knee(
    minutes: Sequence[str],
    x: np.ndarray,
    knee: float,
    dimension_gaps: Sequence[str],
    full_gaps: Sequence[str],
    proximity_minutes: int,
) -> dict[str, Any]:
    if len(x) == 0:
        return {"near": False, "gap_windows": []}
    closest_index = int(np.argmin(np.abs(x - knee)))
    closest_minute = minutes[closest_index]
    source_minutes = sorted(set(dimension_gaps) | set(full_gaps))
    nearby: list[str] = []
    for gap_minute in source_minutes:
        gap_time = parse_datetime(gap_minute)
        knee_time = parse_datetime(closest_minute)
        if abs((gap_time - knee_time).total_seconds()) / 60.0 <= proximity_minutes:
            nearby.append(gap_minute)
    return {
        "near": bool(nearby),
        "candidate_knee_minute": closest_minute,
        "gap_windows": nearby,
    }


def fit_dimensions(
    series: Sequence[dict[str, Any]],
    *,
    config: dict[str, Any],
    dimension_gaps: dict[str, list[int]],
    start: Any,
) -> dict[str, Any]:
    thresholds = config["thresholds"]
    output_cfg = config.get("output", {})
    from datetime import timedelta

    current_time = parse_datetime(config["window"]["current_time"])
    series = [
        row
        for row in series
        if parse_datetime(row["minute_start"]) <= current_time
    ]
    full_gap_minutes = [row["minute_start"] for row in series if row["is_gap"]]
    dimension_gap_times = {
        dimension: [
            format_datetime(start + timedelta(minutes=minute_index))
            for minute_index in indexes
            if start + timedelta(minutes=minute_index) <= current_time
        ]
        for dimension, indexes in dimension_gaps.items()
    }
    dimension_results: list[dict[str, Any]] = []

    for dimension in DIMENSIONS:
        load_key = DIMENSION_META[dimension]["load_key"]
        dimension_gap_set = set(dimension_gap_times.get(dimension, []))
        rows = [
            row
            for row in series
            if not row["is_gap"]
            and row.get(load_key) is not None
            and row["minute_start"] not in dimension_gap_set
        ]
        minutes = [row["minute_start"] for row in rows]
        x = np.asarray([row[load_key] for row in rows], dtype=float)
        curves: list[dict[str, Any]] = []
        fit_errors: list[dict[str, str]] = []
        for metric in (LATENCY, ERROR_RATE):
            series_key = "processing_latency_ms" if metric == LATENCY else metric
            y = np.asarray([row[series_key] for row in rows], dtype=float)
            try:
                curve = fit_curve(
                    dimension=dimension,
                    metric=metric,
                    x=x,
                    y=y,
                    minutes=minutes,
                    min_pre=int(thresholds.get("min_samples_before_knee", 8)),
                    min_post=int(thresholds.get("min_samples_after_knee", 8)),
                    residual_bins=int(output_cfg.get("residual_bins", 12)),
                    top_residual_intervals=int(
                        output_cfg.get("top_residual_intervals", 3)
                    ),
                )
                curves.append(curve)
            except ValueError as error:
                fit_errors.append({"metric": metric, "reason": str(error)})

        if not curves:
            dimension_results.append(
                {
                    "dimension": dimension,
                    "label_zh": DIMENSION_META[dimension]["label_zh"],
                    "load_unit": DIMENSION_META[dimension]["unit"],
                    "curves": [],
                    "saturation_point": {
                        "estimate": None,
                        "confidence_interval_95": [None, None],
                        "confidence_interval_width_pct": None,
                        "latency_error_agreement_pct": None,
                        "method": "not estimable from available data",
                    },
                    "confidence": {
                        "label": "low",
                        "score": 0.0,
                        "reasons": [
                            "no metric curve could be fitted with samples on both sides of a candidate knee",
                            *[item["reason"] for item in fit_errors],
                        ],
                        "candidate_knee_minute": None,
                        "gap_minutes_near_knee": [],
                        "dimension_gap_minutes": dimension_gap_times.get(dimension, []),
                        "full_minute_gaps": full_gap_minutes,
                        "data_gap_impact": "insufficient observations for any candidate knee",
                    },
                    "fit_errors": fit_errors,
                }
            )
            continue

        estimates = [curve["knee"]["saturation_estimate"] for curve in curves]
        weights = (
            [0.65, 0.35]
            if len(curves) == 2
            else [1.0]
        )
        saturation_estimate = float(np.average(estimates, weights=weights))
        ci_low = min(curve["knee"]["confidence_interval_95_profile"][0] for curve in curves)
        ci_high = max(curve["knee"]["confidence_interval_95_profile"][1] for curve in curves)
        ci_low = min(ci_low, saturation_estimate)
        ci_high = max(ci_high, saturation_estimate)
        ci_width_pct = (ci_high - ci_low) / max(1.0, saturation_estimate) * 100.0
        agreement_pct = (
            abs(estimates[0] - estimates[1]) / max(1.0, saturation_estimate) * 100.0
            if len(estimates) == 2
            else None
        )

        full_gap_near = _dimension_gap_near_knee(
            minutes,
            x,
            saturation_estimate,
            dimension_gap_times.get(dimension, []),
            full_gap_minutes,
            int(thresholds.get("gap_knee_proximity_minutes", 5)),
        )
        r2_values = [curve["fit_residuals"]["r2"] for curve in curves]
        min_side_samples = min(
            curve["fit_residuals"]["pre_knee_samples"]
            + curve["fit_residuals"]["post_knee_samples"]
            for curve in curves
        )
        score = 1.0
        reasons: list[str] = []
        if full_gap_near["near"]:
            score -= 0.55
            reasons.append("candidate knee is adjacent to a dimension or full-minute data gap")
        if ci_width_pct > float(thresholds.get("max_ci_width_pct", 18.0)):
            score -= 0.22
            reasons.append("confidence interval is wider than the configured limit")
        if agreement_pct is not None and agreement_pct > 5.0:
            score -= min(0.25, agreement_pct / 40.0)
            reasons.append("latency and error knees disagree")
        if len(curves) < 2:
            score -= 0.30
            reasons.append("only one metric curve was fittable")
        if min(r2_values) < 0.55:
            score -= 0.18
            reasons.append("at least one metric curve has weak explanatory power")
        if min_side_samples < (
            int(thresholds.get("min_samples_before_knee", 8))
            + int(thresholds.get("min_samples_after_knee", 8))
        ):
            score -= 0.20
            reasons.append("insufficient samples on one side of the knee")
        score = max(0.0, min(1.0, score))
        low_threshold = float(thresholds.get("low_confidence_score_below", 0.60))
        if full_gap_near["near"] or score < low_threshold:
            label = "low"
        elif score >= 0.78:
            label = "high"
        else:
            label = "medium"
        if label == "low" and not reasons:
            reasons.append("combined confidence score is below the configured threshold")

        dimension_results.append(
            {
                "dimension": dimension,
                "label_zh": DIMENSION_META[dimension]["label_zh"],
                "load_unit": DIMENSION_META[dimension]["unit"],
                "curves": curves,
                "saturation_point": {
                    "estimate": rounded(saturation_estimate),
                    "confidence_interval_95": [rounded(ci_low), rounded(ci_high)],
                    "confidence_interval_width_pct": rounded(ci_width_pct),
                    "latency_error_agreement_pct": (
                        rounded(agreement_pct) if agreement_pct is not None else None
                    ),
                    "method": "metric-weighted piecewise knees; slope and residual diagnostics retained per curve",
                },
                "confidence": {
                    "label": label,
                    "score": rounded(score),
                    "reasons": reasons,
                    "candidate_knee_minute": full_gap_near.get("candidate_knee_minute"),
                    "gap_minutes_near_knee": full_gap_near.get("gap_windows", []),
                    "dimension_gap_minutes": dimension_gap_times.get(dimension, []),
                    "full_minute_gaps": full_gap_minutes,
                    "data_gap_impact": (
                        "low confidence: knee observations are missing near the candidate breakpoint"
                        if full_gap_near["near"]
                        else "no gap is close enough to invalidate the candidate knee"
                    ),
                },
                "fit_errors": fit_errors,
            }
        )

    return {
        "schema_version": "1.0",
        "fit_model": {
            "description": "linear segment before the knee and exponential approach after it, joined with equal values at the knee",
            "continuity": "value-continuous; slope change is reported at the join",
            "candidate_selection": "grid search over load breakpoints; least-squares inside each segment",
        },
        "dimension_gaps": dimension_gap_times,
        "full_minute_gaps": full_gap_minutes,
        "dimensions": dimension_results,
    }

