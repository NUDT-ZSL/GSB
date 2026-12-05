"""Analytic block tone-mapping curves used by the processing chain."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import numpy as np

CURVE_FAMILY = "gamma_attenuation_v1"


def _as_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    return float(value)


def normalize_curve_params(params: dict[str, Any]) -> dict[str, float]:
    """Return validated, canonical curve parameters."""
    gamma = _as_float(params.get("gamma"), 1.0)
    attenuation = _as_float(params.get("attenuation"), 0.0)
    offset = _as_float(params.get("offset"), 0.0)
    if not (0.2 <= gamma <= 3.0):
        raise ValueError(f"gamma must be in [0.2, 3.0], got {gamma}")
    if not (0.0 <= attenuation <= 1.0):
        raise ValueError(f"attenuation must be in [0, 1], got {attenuation}")
    if not (-1.0 <= offset <= 1.0):
        raise ValueError(f"offset must be in [-1, 1], got {offset}")
    return {
        "family": str(params.get("family", CURVE_FAMILY)),
        "gamma": gamma,
        "attenuation": attenuation,
        "offset": offset,
    }


def params_hash(params: dict[str, Any]) -> str:
    canonical = normalize_curve_params(params)
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def tone_curve(values: np.ndarray | float, params: dict[str, Any]) -> np.ndarray:
    """Apply ``pow(v, gamma) - attenuation * v * (1-v) + offset``.

    The attenuation term is an analytic mid-tone roll-off.  It makes
    attenuation-parameter mismatches distinguishable from gamma/shape
    inconsistencies while keeping the curve differentiable and easy to review.
    """
    normalized = normalize_curve_params(params)
    gamma = normalized["gamma"]
    attenuation = normalized["attenuation"]
    offset = normalized["offset"]
    v = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
    mapped = np.power(v, gamma) - attenuation * v * (1.0 - v) + offset
    return np.clip(mapped, 0.0, 1.0)


def curve_difference(values: np.ndarray | float, params_a: dict[str, Any],
                    params_b: dict[str, Any]) -> np.ndarray:
    """Signed analytic difference ``T_a(v) - T_b(v)``."""
    return tone_curve(values, params_a) - tone_curve(values, params_b)


def attenuation_quadratic(values: np.ndarray | float) -> np.ndarray:
    """The common interval kernel ``v * (1 - v)``."""
    v = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
    return v * (1.0 - v)


def analytic_interval_difference(low: float, high: float,
                                 params_a: dict[str, Any],
                                 params_b: dict[str, Any],
                                 point_count: int = 257) -> dict[str, float]:
    """Evaluate the curve difference on the shared luminance interval."""
    if high <= low:
        raise ValueError(f"invalid common interval: [{low}, {high}]")
    grid = np.linspace(float(low), float(high), int(point_count), dtype=np.float64)
    differences = curve_difference(grid, params_a, params_b)
    midpoint = int(point_count) // 2
    return {
        "interval_low": float(low),
        "interval_high": float(high),
        "grid_mean_delta_a_minus_b": float(np.mean(differences)),
        "grid_mid_delta_a_minus_b": float(differences[midpoint]),
        "grid_abs_mean": float(np.mean(np.abs(differences))),
        "grid_max_abs": float(np.max(np.abs(differences))),
    }


def parameter_contributions(common_values: np.ndarray,
                            params_a: dict[str, Any],
                            params_b: dict[str, Any]) -> dict[str, float]:
    """Decompose signed curve difference into gamma and attenuation terms."""
    pa = normalize_curve_params(params_a)
    pb = normalize_curve_params(params_b)
    v = np.clip(np.asarray(common_values, dtype=np.float64), 0.0, 1.0)
    gamma_term = float(np.mean(np.power(v, pa["gamma"]) - np.power(v, pb["gamma"])))
    attenuation_term = float(
        np.mean(-(pa["attenuation"] - pb["attenuation"]) * attenuation_quadratic(v))
    )
    offset_term = float(pa["offset"] - pb["offset"])
    return {
        "gamma_term_a_minus_b": gamma_term,
        "attenuation_term_a_minus_b": attenuation_term,
        "offset_term_a_minus_b": offset_term,
        "sum_terms": gamma_term + attenuation_term + offset_term,
    }
