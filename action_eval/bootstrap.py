"""Deterministic stratified bootstrap primitives."""

from __future__ import annotations

import hashlib

import numpy as np


def layer_seed(seed: int, layer_id: str, purpose: str = "stratified-query-bootstrap") -> int:
    digest = hashlib.sha256(
        f"{purpose}\0{int(seed)}\0{layer_id}".encode("utf-8")
    ).digest()
    return int.from_bytes(digest[:16], "big", signed=False)


def make_resample_indices(
    seed: int,
    layer_id: str,
    query_count: int,
    bootstrap_samples: int,
) -> np.ndarray:
    if query_count < 1:
        raise ValueError("query_count must be positive")
    generator = np.random.Generator(np.random.PCG64(layer_seed(seed, layer_id)))
    return generator.integers(
        0,
        query_count,
        size=(int(bootstrap_samples), int(query_count)),
        dtype=np.int64,
    )


def index_fingerprint(indices: np.ndarray) -> str:
    payload = np.ascontiguousarray(indices, dtype="<i8").tobytes()
    return hashlib.sha256(payload).hexdigest()


def bootstrap_means(values: np.ndarray, indices: np.ndarray) -> np.ndarray:
    sample_values = np.asarray(values, dtype=float)[indices]
    return sample_values.mean(axis=1)


def combine_weighted_layer_means(
    layer_means: list[np.ndarray], layer_sizes: list[int]
) -> np.ndarray:
    if not layer_means:
        raise ValueError("at least one layer is required")
    if len(layer_means) != len(layer_sizes):
        raise ValueError("layer_means and layer_sizes must have the same length")
    total = sum(layer_sizes)
    combined = np.zeros_like(layer_means[0], dtype=float)
    for means, size in zip(layer_means, layer_sizes):
        combined += float(size) * means
    return combined / float(total)


def empirical_summary(
    samples: np.ndarray,
    point_estimate: float,
    confidence_level: float,
    quantile_levels: list[float],
) -> dict:
    values = np.asarray(samples, dtype=float)
    alpha = (1.0 - confidence_level) / 2.0
    lower, upper = np.quantile(values, [alpha, 1.0 - alpha], method="linear")
    quantiles = {
        f"{level:.4f}".rstrip("0").rstrip("."): float(
            np.quantile(values, level, method="linear")
        )
        for level in quantile_levels
    }
    standard_error = float(np.std(values, ddof=1)) if values.size > 1 else 0.0
    mean = float(np.mean(values))
    return {
        "point_estimate": float(point_estimate),
        "bootstrap_mean": mean,
        "bootstrap_bias": float(mean - point_estimate),
        "standard_error": standard_error,
        "ci_lower": float(lower),
        "ci_upper": float(upper),
        "ci_width": float(upper - lower),
        "quantiles": quantiles,
    }


def paired_bootstrap_test(
    difference_samples: np.ndarray,
    observed_difference: float,
    confidence_level: float,
    quantile_levels: list[float],
    alpha: float,
) -> dict:
    values = np.asarray(difference_samples, dtype=float)
    alpha_two_sided = (1.0 - confidence_level) / 2.0
    low, high = np.quantile(values, [alpha_two_sided, 1.0 - alpha_two_sided], method="linear")

    centered = values - float(np.mean(values))
    observed_abs = abs(float(observed_difference))
    if observed_abs <= 1e-15:
        p_value = 1.0
    else:
        extreme = np.count_nonzero(np.abs(centered) >= observed_abs)
        p_value = float((extreme + 1.0) / (values.size + 1.0))
    p_value = min(1.0, max(0.0, p_value))

    ci_excludes_zero = low > 0.0 or high < 0.0
    significant = bool(p_value < alpha and ci_excludes_zero)
    if significant and observed_difference > 0.0:
        decision = "significant_superior"
        direction = "A>B"
    elif significant and observed_difference < 0.0:
        decision = "significant_inferior"
        direction = "A<B"
    else:
        decision = "not_significant"
        direction = "A>B" if observed_difference > 0.0 else "A<B" if observed_difference < 0.0 else "none"

    return {
        "observed_difference": float(observed_difference),
        "bootstrap_mean_difference": float(np.mean(values)),
        "difference_standard_error": float(np.std(values, ddof=1))
        if values.size > 1
        else 0.0,
        "ci_lower": float(low),
        "ci_upper": float(high),
        "quantiles": {
            f"{level:.4f}".rstrip("0").rstrip("."): float(
                np.quantile(values, level, method="linear")
            )
            for level in quantile_levels
        },
        "p_value": p_value,
        "alpha": float(alpha),
        "significant": significant,
        "decision": decision,
        "direction": direction,
    }
