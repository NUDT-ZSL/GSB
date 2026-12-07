from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from .util import round_float, sha256_json


FEATURE_NAMES = (
    "phase_mean",
    "fringe_contrast",
    "local_slope_rms",
    "fringe_density",
)

FEATURE_INPUTS = {
    "phase_mean": ("phase_sequence",),
    "fringe_contrast": ("phase_sequence",),
    "local_slope_rms": ("phase_sequence",),
    "fringe_density": ("record.fringe_density",),
}


def base_feature_specs() -> dict[str, dict[str, Any]]:
    return {
        "phase_mean": {
            "method": "arithmetic_mean",
            "params": {"trim": "none"},
        },
        "fringe_contrast": {
            "method": "robust_peak_to_peak_ratio",
            "params": {
                "lower_percentile": 5.0,
                "upper_percentile": 95.0,
                "denominator": "sum",
            },
        },
        "local_slope_rms": {
            "method": "smoothed_first_difference_rms",
            "params": {
                "smoothing_window": 5,
                "difference_order": 1,
                "high_order_weight": 0.0,
                "high_order_difference_order": 0,
            },
        },
        "fringe_density": {
            "method": "recorded_fringe_density",
            "params": {"source": "record.fringe_density"},
        },
    }


def upgraded_feature_specs(high_order_weight: float = 0.45) -> dict[str, dict[str, Any]]:
    specs = base_feature_specs()
    specs["local_slope_rms"] = {
        "method": "smoothed_first_plus_high_order_rms",
        "params": {
            "smoothing_window": 5,
            "difference_order": 1,
            "high_order_weight": high_order_weight,
            "high_order_difference_order": 2,
        },
    }
    return specs


def feature_spec_hash(spec: Mapping[str, Any]) -> str:
    return sha256_json(spec)


def changed_features(
    from_specs: Mapping[str, Mapping[str, Any]],
    to_specs: Mapping[str, Mapping[str, Any]],
) -> dict[str, list[str]]:
    """Map affected feature name to the dependency inputs that changed."""

    changed: dict[str, list[str]] = {}
    for feature in FEATURE_NAMES:
        before = from_specs.get(feature, {})
        after = to_specs.get(feature, {})
        if feature_spec_hash(before) != feature_spec_hash(after):
            changed[feature] = list(FEATURE_INPUTS[feature])
    return changed


def _moving_average(values: np.ndarray, window: int) -> np.ndarray:
    if window <= 1:
        return values
    half = window // 2
    padded = np.pad(values, (half, half), mode="edge")
    kernel = np.ones(window, dtype=float) / float(window)
    return np.convolve(padded, kernel, mode="valid")


def compute_feature(
    feature_name: str,
    phase_sequence: Sequence[float],
    fringe_density: float,
    spec: Mapping[str, Any],
) -> float:
    phase = np.asarray(phase_sequence, dtype=float)
    if phase.size < 4:
        raise ValueError("phase sequence must contain at least four points")
    params = spec.get("params", {})
    method = spec.get("method")

    if feature_name == "phase_mean":
        if method != "arithmetic_mean":
            raise ValueError(f"unsupported phase_mean method: {method!r}")
        value = float(np.mean(phase))
    elif feature_name == "fringe_contrast":
        if method != "robust_peak_to_peak_ratio":
            raise ValueError(f"unsupported fringe_contrast method: {method!r}")
        low = float(np.percentile(phase, float(params.get("lower_percentile", 5.0))))
        high = float(np.percentile(phase, float(params.get("upper_percentile", 95.0))))
        denominator = high + low
        if params.get("denominator", "sum") != "sum":
            raise ValueError("only denominator='sum' is supported")
        if abs(denominator) < 1e-12:
            raise ValueError("fringe contrast denominator is zero")
        value = (high - low) / denominator
    elif feature_name == "local_slope_rms":
        if method not in {
            "smoothed_first_difference_rms",
            "smoothed_first_plus_high_order_rms",
        }:
            raise ValueError(f"unsupported local_slope_rms method: {method!r}")
        if int(params.get("difference_order", 1)) != 1:
            raise ValueError("local slope first-order difference_order must be 1")
        smoothed = _moving_average(phase, int(params.get("smoothing_window", 1)))
        first_diff = np.diff(smoothed, n=1)
        first_term = float(np.mean(first_diff**2))
        high_order_weight = float(params.get("high_order_weight", 0.0))
        if method == "smoothed_first_plus_high_order_rms":
            order = int(params.get("high_order_difference_order", 2))
            if order != 2:
                raise ValueError("upgraded local slope requires second-order difference")
            high_diff = np.diff(phase, n=order)
            high_term = float(np.mean(high_diff**2))
            value = float(np.sqrt(first_term + high_order_weight * high_term))
        else:
            if high_order_weight != 0.0:
                raise ValueError("base local slope cannot use a high-order weight")
            value = float(np.sqrt(first_term))
    elif feature_name == "fringe_density":
        if method != "recorded_fringe_density":
            raise ValueError(f"unsupported fringe_density method: {method!r}")
        value = float(fringe_density)
    else:
        raise KeyError(feature_name)

    return round_float(value, 10)


def compute_features(
    phase_sequence: Sequence[float],
    fringe_density: float,
    feature_specs: Mapping[str, Mapping[str, Any]],
) -> dict[str, float]:
    return {
        feature: compute_feature(feature, phase_sequence, fringe_density, feature_specs[feature])
        for feature in FEATURE_NAMES
    }


@dataclass(frozen=True)
class FeatureDependency:
    feature_name: str
    inputs: tuple[str, ...]

