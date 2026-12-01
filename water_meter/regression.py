"""Gaussian-process regression for hourly water-use series."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np


@dataclass
class KernelParams:
    trend_length_scale: float = 48.0
    periodic_length_scale: float = 6.0
    signal_variance: float = 1.0
    periodic_amplitude: float = 0.5
    noise_variance: float = 0.10
    rational_quadratic_alpha: float = 2.0
    period_hours: float = 24.0

    def to_dict(self) -> dict[str, float]:
        return asdict(self)


def _linear_mean(time: np.ndarray, coefficients: np.ndarray) -> np.ndarray:
    return coefficients[0] + coefficients[1] * time


def _kernel(
    left: np.ndarray,
    right: np.ndarray,
    params: KernelParams,
) -> np.ndarray:
    distance = np.abs(left[:, None] - right[None, :])
    long_term = (
        1.0
        + distance**2
        / (2.0 * params.rational_quadratic_alpha * params.trend_length_scale**2)
    ) ** (-params.rational_quadratic_alpha)
    periodic = np.exp(
        -2.0
        * (
            np.sin(np.pi * distance / params.period_hours)
            / params.periodic_length_scale
        )
        ** 2
    )
    return params.signal_variance * (long_term + params.periodic_amplitude * periodic)


def _log_marginal(
    time: np.ndarray,
    target: np.ndarray,
    params: KernelParams,
) -> float:
    kernel = _kernel(time, time, params)
    kernel += np.eye(time.size) * (params.noise_variance + 1.0e-10)
    try:
        chol = np.linalg.cholesky(kernel)
    except np.linalg.LinAlgError:
        return -math.inf
    alpha = np.linalg.solve(chol.T, np.linalg.solve(chol, target))
    log_det = 2.0 * float(np.sum(np.log(np.diag(chol))))
    return float(
        -0.5 * target @ alpha - 0.5 * log_det - 0.5 * time.size * math.log(2 * math.pi)
    )


class WaterUsageGP:
    """GP regression with a linear long-term mean and two-part kernel."""

    def __init__(
        self,
        *,
        interval_level: float = 0.95,
        period_hours: float = 24.0,
    ) -> None:
        if not 0.0 < interval_level < 1.0:
            raise ValueError("interval_level must be in (0, 1)")
        self.interval_level = float(interval_level)
        self.period_hours = float(period_hours)
        self.time_: np.ndarray | None = None
        self.target_: np.ndarray | None = None
        self.mean_coefficients_: np.ndarray | None = None
        self.residual_scale_: float = 1.0
        self.params_: KernelParams | None = None
        self.chol_: np.ndarray | None = None
        self.alpha_: np.ndarray | None = None
        self.marginal_log_likelihood_: float = -math.inf
        self.optimization_trace_: list[dict[str, Any]] = []

    def _optimize_on_subset(
        self,
        time: np.ndarray,
        residual: np.ndarray,
    ) -> tuple[KernelParams, float]:
        if time.size > 90:
            step = int(math.ceil(time.size / 90.0))
            indices = np.arange(0, time.size, step)
            if indices[-1] != time.size - 1:
                indices = np.append(indices, time.size - 1)
            optimize_time = time[indices]
            optimize_residual = residual[indices]
        else:
            optimize_time = time
            optimize_residual = residual

        params = KernelParams(period_hours=self.period_hours)
        candidates: dict[str, tuple[float, ...]] = {
            "trend_length_scale": (12.0, 24.0, 48.0, 96.0),
            "periodic_length_scale": (3.0, 6.0, 12.0),
            "signal_variance": (0.35, 0.7, 1.2),
            "periodic_amplitude": (0.2, 0.5, 0.9),
            "noise_variance": (0.05, 0.1, 0.2),
        }
        current = _log_marginal(optimize_time, optimize_residual, params)
        trace: list[dict[str, Any]] = []
        for _ in range(2):
            changed = False
            for field, values in candidates.items():
                best_value = getattr(params, field)
                best_score = current
                for candidate in values:
                    trial = KernelParams(**params.to_dict())
                    setattr(trial, field, float(candidate))
                    score = _log_marginal(optimize_time, optimize_residual, trial)
                    if score > best_score + 1.0e-12:
                        best_score = score
                        best_value = float(candidate)
                if best_value != getattr(params, field):
                    setattr(params, field, best_value)
                    current = best_score
                    changed = True
                    trace.append(
                        {
                            "parameter": field,
                            "value": best_value,
                            "subset_log_marginal_likelihood": float(best_score),
                        }
                    )
            if not changed:
                break
        self.optimization_trace_ = trace
        return params, current

    def fit(self, time: np.ndarray, values: np.ndarray) -> "WaterUsageGP":
        t = np.asarray(time, dtype=np.float64)
        y = np.asarray(values, dtype=np.float64)
        if t.ndim != 1 or y.ndim != 1 or t.size != y.size:
            raise ValueError("time and values must be equal-length one-dimensional arrays")
        if t.size < 12:
            raise ValueError("at least 12 observations are required")
        if not np.all(np.isfinite(t)) or not np.all(np.isfinite(y)):
            raise ValueError("time series contains NaN or infinity")
        order = np.argsort(t, kind="stable")
        t = t[order]
        y = y[order]
        self.time_ = t
        self.target_ = y

        design = np.column_stack([np.ones(t.size), t - float(np.mean(t))])
        coefficients, _, _, _ = np.linalg.lstsq(design, y, rcond=None)
        trend = design @ coefficients
        residual = y - trend
        scale = float(np.std(residual))
        if scale < 1.0e-9:
            scale = max(float(np.std(y)), 1.0e-6)
        normalized = residual / scale

        params, subset_logml = self._optimize_on_subset(t, normalized)
        kernel = _kernel(t, t, params)
        kernel += np.eye(t.size) * (params.noise_variance + 1.0e-10)
        chol = np.linalg.cholesky(kernel)
        alpha = np.linalg.solve(chol.T, np.linalg.solve(chol, normalized))
        log_det = 2.0 * float(np.sum(np.log(np.diag(chol))))
        logml = float(
            -0.5 * normalized @ alpha
            - 0.5 * log_det
            - 0.5 * t.size * math.log(2.0 * math.pi)
        )
        self.params_ = params
        self.mean_coefficients_ = coefficients
        self.residual_scale_ = scale
        self.chol_ = chol
        self.alpha_ = alpha
        self.marginal_log_likelihood_ = logml
        self.optimization_trace_.append(
            {
                "parameter": "full_fit",
                "subset_log_marginal_likelihood": float(subset_logml),
                "full_log_marginal_likelihood": float(logml),
            }
        )
        return self

    def predict(self, time: np.ndarray) -> dict[str, Any]:
        if (
            self.time_ is None
            or self.params_ is None
            or self.mean_coefficients_ is None
            or self.chol_ is None
            or self.alpha_ is None
        ):
            raise RuntimeError("regressor has not been fitted")
        query = np.asarray(time, dtype=np.float64)
        if query.ndim != 1:
            raise ValueError("query time must be one-dimensional")
        mean_trend = (
            self.mean_coefficients_[0]
            + self.mean_coefficients_[1] * (query - float(np.mean(self.time_)))
        )
        cross = _kernel(self.time_, query, self.params_)
        latent_mean = cross.T @ self.alpha_
        solved = np.linalg.solve(self.chol_, cross)
        latent_variance = np.maximum(
            self.params_.signal_variance
            * (1.0 + self.params_.periodic_amplitude)
            - np.sum(solved * solved, axis=0),
            0.0,
        )
        predictive_mean = mean_trend + self.residual_scale_ * latent_mean
        predictive_variance = self.residual_scale_**2 * (
            latent_variance + self.params_.noise_variance
        )
        z = float(
            np.sqrt(2.0)
            * _erfinv(2.0 * self.interval_level - 1.0)
        )
        standard_deviation = np.sqrt(np.maximum(predictive_variance, 0.0))
        return {
            "time": query,
            "mean": predictive_mean,
            "variance": predictive_variance,
            "std": standard_deviation,
            "lower": predictive_mean - z * standard_deviation,
            "upper": predictive_mean + z * standard_deviation,
            "z": z,
        }

    def metadata(self) -> dict[str, Any]:
        if self.params_ is None or self.mean_coefficients_ is None:
            raise RuntimeError("regressor has not been fitted")
        return {
            "model": "GP regression: linear mean + rational-quadratic long-term + daily periodic kernel",
            "kernel_params": self.params_.to_dict(),
            "mean_coefficients": {
                "intercept": float(self.mean_coefficients_[0]),
                "slope_per_hour_centered": float(self.mean_coefficients_[1]),
            },
            "residual_scale": float(self.residual_scale_),
            "marginal_log_likelihood": float(self.marginal_log_likelihood_),
            "optimization_trace": self.optimization_trace_,
            "interval_level": float(self.interval_level),
        }


def _erfinv(value: float) -> float:
    """Acklam's rational approximation, sufficient for interval quantiles."""

    if value <= -1.0:
        return -math.inf
    if value >= 1.0:
        return math.inf
    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )
    plow = 0.02425
    phigh = 1.0 - plow
    if value < plow:
        q = math.sqrt(-2.0 * math.log(value))
        return (
            (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
            / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
        )
    if value > phigh:
        q = math.sqrt(-2.0 * math.log(1.0 - value))
        return -(
            (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
            / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
        )
    q = value - 0.5
    r = q * q
    return (
        (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
        * q
        / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
    )


def interval_diagnostics(
    observed: np.ndarray,
    mean: np.ndarray,
    lower: np.ndarray,
    upper: np.ndarray,
) -> dict[str, float]:
    y = np.asarray(observed, dtype=np.float64)
    center = np.asarray(mean, dtype=np.float64)
    low = np.asarray(lower, dtype=np.float64)
    high = np.asarray(upper, dtype=np.float64)
    if not (y.size == center.size == low.size == high.size):
        raise ValueError("observed and predictive arrays must have equal length")
    outside = (y < low) | (y > high)
    boundary_distance = np.maximum(np.maximum(low - y, y - high), 0.0)
    half_width = np.maximum((high - low) / 2.0, 1.0e-9)
    exceeded_margin = np.maximum(boundary_distance / half_width, 0.0)
    outside_ratio = float(np.mean(outside))
    flow_score = float(
        np.clip(0.75 * outside_ratio + 0.25 * np.mean(exceeded_margin), 0.0, 1.0)
    )
    return {
        "outside_count": int(np.sum(outside)),
        "outside_ratio": outside_ratio,
        "mean_exceeded_margin": float(np.mean(exceeded_margin)),
        "flow_score": flow_score,
        "mean_absolute_error": float(np.mean(np.abs(y - center))),
        "coverage": float(np.mean(~outside)),
    }
