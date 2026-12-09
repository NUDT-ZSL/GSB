"""Small-sample binomial/hypergeometric utilities without SciPy."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np


Z95 = 1.959963984540054


@dataclass(frozen=True)
class Interval:
    low: float
    high: float
    method: str
    variance: float

    @property
    def width(self) -> float:
        return max(0.0, self.high - self.low)

    def as_list(self) -> list[float]:
        return [self.low, self.high]


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (NR, 6.4)."""

    eps = 3.0e-14
    fpmin = 1.0e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c

        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return h


def regularized_beta(x: float, a: float, b: float) -> float:
    if a <= 0 or b <= 0:
        raise ValueError("beta shape parameters must be positive")
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_bt = (
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log1p(-x)
    )
    threshold = (a + 1.0) / (a + b + 2.0)
    if x <= threshold:
        bt = math.exp(log_bt)
        return bt * _betacf(a, b, x) / a
    bt = math.exp(log_bt)
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def beta_ppf(q: float, a: float, b: float) -> float:
    if q <= 0.0:
        return 0.0
    if q >= 1.0:
        return 1.0
    low = 0.0
    high = 1.0
    for _ in range(90):
        middle = (low + high) / 2.0
        cdf = regularized_beta(middle, a, b)
        if cdf < q:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0


def beta_interval(y: float, n: float, prior_y: float, prior_n: float) -> Interval:
    """Equal-tailed 95% Beta posterior interval with independent audit prior."""

    a = max(1.0e-9, y + prior_y + 0.5)
    b = max(1.0e-9, (n - y) + (prior_n - prior_y) + 0.5)
    low = beta_ppf(0.025, a, b)
    high = beta_ppf(0.975, a, b)
    mean = a / (a + b)
    variance = a * b / ((a + b) ** 2 * (a + b + 1.0))
    return Interval(low=low, high=high, method="beta_audit_prior", variance=variance)


def jeffreys_interval(y: float, n: float) -> Interval:
    a = max(0.5, y + 0.5)
    b = max(0.5, n - y + 0.5)
    low = beta_ppf(0.025, a, b)
    high = beta_ppf(0.975, a, b)
    variance = a * b / ((a + b) ** 2 * (a + b + 1.0))
    return Interval(low=low, high=high, method="jeffreys", variance=variance)


def finite_population_factor(n: float, population_size: float) -> float:
    if population_size <= 1.0 or n <= 0.0:
        return 1.0
    if population_size <= n:
        return 0.0
    return max(0.0, (population_size - n) / (population_size - 1.0))


def wilson_interval(
    y: float,
    n: float,
    population_size: float | None = None,
    *,
    z: float = Z95,
) -> Interval:
    """Wilson score interval, optionally with a finite-population correction."""

    if n <= 0.0:
        return Interval(low=0.0, high=1.0, method="no_sample", variance=0.25)
    p = min(1.0, max(0.0, y / n))
    population = float(population_size) if population_size is not None else float("inf")
    fpc = finite_population_factor(n, population)
    if fpc <= 0.0:
        result = jeffreys_interval(y, n)
        return Interval(
            low=result.low,
            high=result.high,
            method="jeffreys_full_census_nonzero_width",
            variance=result.variance,
        )

    effective_n = n / fpc
    denominator = 1.0 + z * z / effective_n
    center = (p + z * z / (2.0 * effective_n)) / denominator
    half = (
        z
        * math.sqrt(
            p * (1.0 - p) / effective_n + z * z / (4.0 * effective_n * effective_n)
        )
        / denominator
    )
    low = max(0.0, center - half)
    high = min(1.0, center + half)
    variance = fpc * p * (1.0 - p) / max(1.0, n) if n > 1 else (half / z) ** 2
    return Interval(low=low, high=high, method="wilson_fpc", variance=variance)


def normal_interval(
    point: float,
    variance: float,
    *,
    z: float = Z95,
) -> Interval:
    half = z * math.sqrt(max(0.0, variance))
    return Interval(
        low=max(0.0, point - half),
        high=min(1.0, point + half),
        method="stratified_design_normal",
        variance=max(0.0, variance),
    )


def hypergeom_support(population_size: int, successes: int, sample_size: int) -> tuple[int, int]:
    low = max(0, sample_size - (population_size - successes))
    high = min(sample_size, successes)
    return low, high


def hypergeom_logpmf(
    y: int, population_size: int, successes: int, sample_size: int
) -> float:
    if y < 0 or y > sample_size:
        return -math.inf
    if successes < 0 or successes > population_size:
        return -math.inf
    return (
        math.lgamma(successes + 1)
        - math.lgamma(y + 1)
        - math.lgamma(successes - y + 1)
        + math.lgamma(population_size - successes + 1)
        - math.lgamma(sample_size - y + 1)
        - math.lgamma(population_size - successes - sample_size + y + 1)
        - math.lgamma(population_size + 1)
        + math.lgamma(sample_size + 1)
        + math.lgamma(population_size - sample_size + 1)
    )


def hypergeom_pmf_grid(
    population_size: int, successes: int, sample_size: int
) -> tuple[np.ndarray, np.ndarray]:
    low, high = hypergeom_support(population_size, successes, sample_size)
    if low > high:
        return (
            np.asarray([], dtype=float),
            np.asarray([], dtype=float),
        )
    y_grid = np.arange(low, high + 1, dtype=float)
    logs = np.asarray(
        [
            hypergeom_logpmf(int(y), population_size, successes, sample_size)
            for y in y_grid
        ],
        dtype=float,
    )
    finite = np.isfinite(logs)
    if not finite.any():
        return (
            np.asarray([], dtype=float),
            np.asarray([], dtype=float),
        )
    logs -= logs[finite].max()
    probabilities = np.exp(logs)
    total = probabilities.sum()
    if total <= 0:
        return (
            np.asarray([], dtype=float),
            np.asarray([], dtype=float),
        )
    probabilities /= total
    return y_grid, probabilities


def exact_interval_performance(
    population_size: int,
    successes: int,
    sample_size: int,
    interval_fn: Callable[[float, float], Interval],
    true_proportion: float | None = None,
) -> dict[str, float]:
    """Exact hypergeometric coverage, average width and design bias."""

    if true_proportion is None:
        true_proportion = successes / float(population_size)
    y_grid, probabilities = hypergeom_pmf_grid(population_size, successes, sample_size)
    if len(y_grid) == 0:
        return {
            "coverage": float("nan"),
            "average_width": float("nan"),
            "expected_point": float("nan"),
            "design_bias_pp": float("nan"),
        }
    coverage = 0.0
    width = 0.0
    expected_point = 0.0
    for y, probability in zip(y_grid, probabilities):
        interval = interval_fn(float(y), float(sample_size))
        expected_point += probability * (y / float(sample_size))
        coverage += probability * (
            1.0 if interval.low <= true_proportion <= interval.high else 0.0
        )
        width += probability * interval.width
    return {
        "coverage": float(coverage),
        "average_width": float(width),
        "expected_point": float(expected_point),
        "design_bias_pp": float((expected_point - true_proportion) * 100.0),
    }


def split_counts(y: np.ndarray, n: np.ndarray, index: int) -> tuple[float, float, float, float]:
    return (
        float(np.sum(y[:index])),
        float(np.sum(n[:index])),
        float(np.sum(y[index:])),
        float(np.sum(n[index:])),
    )


def binomial_log_likelihood(y: float, n: float) -> float:
    if n <= 0:
        return 0.0
    p = y / n
    if p <= 0.0 or p >= 1.0:
        return 0.0
    return y * math.log(p) + (n - y) * math.log1p(-p)


def two_segment_log_likelihood(
    y: np.ndarray, n: np.ndarray, index: int
) -> float:
    y_left, n_left, y_right, n_right = split_counts(y, n, index)
    return binomial_log_likelihood(y_left, n_left) + binomial_log_likelihood(
        y_right, n_right
    )

