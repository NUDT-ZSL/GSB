"""Error metrics for low-precision versus FP32 reference outputs."""

from __future__ import annotations

from typing import Any

import numpy as np


DEFAULT_QUANTILES = (0.5, 0.9, 0.99, 0.999, 1.0)


def _quantiles(values: np.ndarray, quantiles: tuple[float, ...]) -> dict[str, float]:
    def label(q: float) -> str:
        if q >= 1.0:
            return "p100"
        if q == 0.999:
            return "p999"
        return f"p{int(round(q * 100))}"

    if values.size == 0:
        return {label(q): 0.0 for q in quantiles}
    sampled = np.quantile(
        values.astype(np.float64, copy=False),
        np.asarray(quantiles, dtype=np.float64),
        method="linear",
    )
    result: dict[str, float] = {}
    for q, value in zip(quantiles, sampled):
        result[label(q)] = float(value)
    return result


def error_metrics(
    candidate: np.ndarray,
    reference: np.ndarray,
    *,
    abs_tolerance: float,
    quantiles: tuple[float, ...] = DEFAULT_QUANTILES,
) -> dict[str, Any]:
    candidate_fp32 = np.asarray(candidate, dtype=np.float32)
    reference_fp32 = np.asarray(reference, dtype=np.float32)
    if candidate_fp32.shape != reference_fp32.shape:
        raise ValueError(
            f"shape mismatch: candidate {candidate_fp32.shape} vs reference {reference_fp32.shape}"
        )
    if not np.all(np.isfinite(candidate_fp32)):
        raise ValueError("candidate output contains NaN or Inf")
    if not np.all(np.isfinite(reference_fp32)):
        raise ValueError("reference output contains NaN or Inf")

    difference = np.abs(
        candidate_fp32.astype(np.float64, copy=False)
        - reference_fp32.astype(np.float64, copy=False)
    )
    reference_abs = np.abs(reference_fp32.astype(np.float64, copy=False))
    relative = difference / np.maximum(reference_abs, 1.0e-12)
    absolute_quantiles = _quantiles(difference, quantiles)
    relative_quantiles = _quantiles(relative, quantiles)
    element_count = int(difference.size)
    within = int(np.count_nonzero(difference <= float(abs_tolerance)))

    return {
        "element_count": element_count,
        "max_abs_error": float(np.max(difference, initial=0.0)),
        "mean_abs_error": float(np.mean(difference, dtype=np.float64))
        if element_count
        else 0.0,
        "rmse": float(np.sqrt(np.mean(difference * difference, dtype=np.float64)))
        if element_count
        else 0.0,
        "max_relative_error": float(np.max(relative, initial=0.0)),
        "abs_error_quantiles": absolute_quantiles,
        "relative_error_quantiles": relative_quantiles,
        "within_abs_tolerance_count": within,
        "within_abs_tolerance_fraction": (within / element_count)
        if element_count
        else 1.0,
        "abs_tolerance": float(abs_tolerance),
        "relative_definition": "abs(candidate-reference) / max(abs(reference), 1e-12)",
    }
