"""Artificial Gaussian-blur calibration and monotonicity audit."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import numpy as np

from .imageops import gaussian_filter, gradient_energy, luminance, weighted_variance
from .synth import _smooth_noise, make_layer_textures


FEATURE_SCALES_HIGHPASS = (1.5, 2.5, 4.0)
FEATURE_SCALES_GRADIENT = (0.35, 0.7, 1.4, 2.8)
FEATURE_NAMES = (
    "hp1/grad0",
    "hp2/grad0",
    "hp3/grad0",
    "hp1/grad1",
    "hp2/grad2",
    "grad0/grad1",
    "grad1/grad2",
    "grad2/grad3",
)


@dataclass
class CalibrationSample:
    pattern: str
    truth: float
    raw_estimate: float


@dataclass
class RegressionModel:
    family: str
    coefficient: np.ndarray
    feature_mean: np.ndarray
    feature_std: np.ndarray
    truth_grid: np.ndarray
    pattern_predictions: np.ndarray
    pattern_names: tuple[str, ...]
    median_prediction: np.ndarray
    median_bias: np.ndarray
    invalid_intervals: list[dict[str, Any]]
    reliable_range: tuple[float, float]
    monotonicity: dict[str, Any]

    def predict_features(self, features: np.ndarray) -> np.ndarray:
        features = np.asarray(features, dtype=np.float64)
        if features.ndim != 2 or features.shape[1] != self.feature_mean.size:
            raise ValueError("feature matrix has an unexpected shape")
        z = (features - self.feature_mean) / self.feature_std
        design = _polynomial_design(z)
        raw = design @ self.coefficient
        return np.clip(raw, 0.0, float(self.truth_grid[-1] + 1.0))

    def is_reliable(self, radius: float) -> tuple[bool, str | None]:
        if not np.isfinite(radius):
            return False, "non_finite_estimate"
        low, high = self.reliable_range
        if radius < low:
            return False, "below_reliable_scale_range"
        if radius > high:
            return False, "above_reliable_scale_range"
        for interval in self.invalid_intervals:
            lower = float(interval["lower"])
            upper = float(interval["upper"])
            if lower <= radius <= upper:
                return False, str(interval["reason"])
        return True, None

    def clamp_for_synthesis(self, radius: float) -> tuple[float, bool, str | None]:
        reliable, reason = self.is_reliable(radius)
        low, high = self.reliable_range
        if reliable:
            return float(radius), False, None
        return float(np.clip(radius, low, high)), True, reason

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "family": self.family,
            "feature_names": list(FEATURE_NAMES),
            "truth_grid": self.truth_grid.tolist(),
            "median_prediction": self.median_prediction.tolist(),
            "median_bias": self.median_bias.tolist(),
            "reliable_range": {
                "lower": float(self.reliable_range[0]),
                "upper": float(self.reliable_range[1]),
            },
            "invalid_intervals": self.invalid_intervals,
            "monotonicity": self.monotonicity,
            "pattern_names": list(self.pattern_names),
        }


@dataclass
class CalibrationResult:
    models: dict[str, RegressionModel]
    sample_count: int

    @property
    def default_family(self) -> str:
        return "generic" if "generic" in self.models else next(iter(self.models))

    def model_for_family(self, family: str | None) -> RegressionModel:
        if family is not None and family in self.models:
            return self.models[family]
        return self.models[self.default_family]

    def predict_features(self, features: np.ndarray, family: str | None = None) -> np.ndarray:
        return self.model_for_family(family).predict_features(features)

    def is_reliable(
        self, radius: float, family: str | None = None
    ) -> tuple[bool, str | None]:
        return self.model_for_family(family).is_reliable(radius)

    def clamp_for_synthesis(
        self, radius: float, family: str | None = None
    ) -> tuple[float, bool, str | None]:
        return self.model_for_family(family).clamp_for_synthesis(radius)

    def invalid_intervals_for(self, family: str | None = None) -> list[dict[str, Any]]:
        return self.model_for_family(family).invalid_intervals

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "feature_names": list(FEATURE_NAMES),
            "sample_count": self.sample_count,
            "default_family": self.default_family,
            "models": {
                family: model.as_dict() for family, model in sorted(self.models.items())
            },
        }


def _polynomial_design(z: np.ndarray) -> np.ndarray:
    columns: list[np.ndarray] = [np.ones(z.shape[0], dtype=np.float64)]
    columns.extend(z[:, index] for index in range(z.shape[1]))
    columns.extend(z[:, index] ** 2 for index in range(z.shape[1]))
    for first in range(z.shape[1]):
        for second in range(first + 1, z.shape[1]):
            columns.append(z[:, first] * z[:, second])
    return np.stack(columns, axis=1)


def response_features(image: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Build a scale-space clarity response descriptor.

    High-pass local contrast supplies the absolute energy scale while
    neighbouring-scale gradient ratios encode how the edge profile widens.
    Ratios make the descriptor insensitive to illumination and texture gain.
    """

    lum = luminance(np.asarray(image, dtype=np.float64))
    mask = np.asarray(weights, dtype=np.float64)
    if lum.shape != mask.shape:
        raise ValueError("image and weights must share a spatial shape")
    active = mask > 0
    if int(active.sum()) < 64:
        raise ValueError("not enough valid pixels for radius estimation")

    highpass_values = []
    for scale in FEATURE_SCALES_HIGHPASS:
        highpass = lum - gaussian_filter(lum, scale)
        highpass_values.append(weighted_variance(highpass, active.astype(np.float64)))
    gradient_values = [
        weighted_mean_safe(gradient_energy(lum, scale), active.astype(np.float64))
        for scale in FEATURE_SCALES_GRADIENT
    ]
    values = np.asarray(highpass_values + gradient_values, dtype=np.float64)
    values = np.maximum(values, 1e-10)
    hp1, hp2, hp3, grad0, grad1, grad2, grad3 = values
    ratios = np.array(
        [
            hp1 / grad0,
            hp2 / grad0,
            hp3 / grad0,
            hp1 / grad1,
            hp2 / grad2,
            grad0 / grad1,
            grad1 / grad2,
            grad2 / grad3,
        ],
        dtype=np.float64,
    )
    if not np.isfinite(ratios).all():
        raise ValueError("non-finite clarity response")
    return np.log(np.maximum(ratios, 1e-10))


def weighted_mean_safe(values: np.ndarray, weights: np.ndarray) -> float:
    denominator = float(weights.sum())
    if denominator <= 1e-12:
        return float("nan")
    return float(np.sum(values * weights) / denominator)


def _generic_patterns(seed: int) -> list[tuple[str, np.ndarray]]:
    rng = np.random.Generator(np.random.PCG64(seed + 4409))
    height = width = 112
    yy, xx = np.mgrid[0:height, 0:width]
    patterns: list[tuple[str, np.ndarray]] = []
    base_noise = _smooth_noise(rng, (height, width), 0.35)
    patterns.append(("fine_noise", base_noise))
    patterns.append(
        (
            "stripes",
            np.sin(xx / 1.55 + yy / 4.1) + 0.45 * np.sin(yy / 1.35 + 0.3),
        )
    )
    patterns.append(
        (
            "zone_plate",
            np.sin(0.9 * (xx - 56) ** 2 / 50.0 + 0.9 * (yy - 56) ** 2 / 50.0),
        )
    )
    checker = (((xx // 9) + (yy // 9)) % 2).astype(np.float64) * 2.0 - 1.0
    patterns.append(("checker", checker))
    disk = 1.0 - 2.0 * (((xx - 56) ** 2 + (yy - 56) ** 2) > 29**2)
    patterns.append(("disk", disk))
    glaze = (
        0.17 * _smooth_noise(rng, (height, width), 2.8)
        + 0.22 * _smooth_noise(rng, (height, width), 0.75)
        + 0.38 * base_noise
        + 0.13 * np.sin(np.sqrt((xx - 56) ** 2 + (yy - 56) ** 2) / 3.0)
    )
    patterns.append(("glaze", glaze))
    for repetition in range(8):
        layer_seed = seed + 9001 + repetition * 73
        textures = make_layer_textures(
            height,
            width,
            np.random.Generator(np.random.PCG64(layer_seed)),
        )
        for layer, name in enumerate(("foreground", "glazed_subject", "background")):
            patterns.append((f"{name}_{repetition}", luminance(textures[:, :, layer, :])))
    for index, (name, image) in enumerate(patterns):
        patterns[index] = (name, _normalize_pattern(np.asarray(image, dtype=np.float64)))
    return patterns


def _normalize_pattern(image: np.ndarray) -> np.ndarray:
    centered = image - float(image.mean())
    scale = float(centered.std())
    if scale < 1e-9:
        scale = 1.0
    return centered / scale


@lru_cache(maxsize=4)
def build_calibration(
    *,
    seed: int = 20261206,
    max_radius: float = 5.25,
    step: float = 0.125,
    ridge: float = 3e-3,
    sensor_noise: float = 0.008,
) -> CalibrationResult:
    patterns = _generic_patterns(seed)
    truth_grid = np.arange(0.0, max_radius + 0.5 * step, step, dtype=np.float64)
    noise_rng = np.random.Generator(np.random.PCG64(seed + 5519))
    height, width = patterns[0][1].shape
    weights = np.ones((height, width), dtype=np.float64)
    weights[:4, :] = 0.0
    weights[-4:, :] = 0.0
    weights[:, :4] = 0.0
    weights[:, -4:] = 0.0

    grouped: dict[str, list[tuple[str, np.ndarray, np.ndarray]]] = {
        "generic": [],
        "foreground": [],
        "subject": [],
        "background": [],
    }
    for pattern_name, pattern in patterns:
        pattern_features = []
        for truth in truth_grid:
            blurred = gaussian_filter(pattern, float(truth), reflect=True)
            noisy = blurred + noise_rng.normal(scale=sensor_noise, size=blurred.shape)
            features = response_features(noisy, weights)
            pattern_features.append(features)
        feature_stack = np.stack(pattern_features, axis=0)
        family = _pattern_family(pattern_name)
        if family != "generic":
            grouped[family].append((pattern_name, feature_stack, np.asarray(pattern)))
        grouped["generic"].append((pattern_name, feature_stack, np.asarray(pattern)))

    models: dict[str, RegressionModel] = {}
    sample_count = 0
    for family, family_patterns in grouped.items():
        if not family_patterns:
            continue
        if family == "generic":
            # The generic model is trained on every texture family so it remains
            # usable when a caller supplies names that carry no role semantics.
            training = family_patterns
        else:
            training = [
                entry for entry in family_patterns if entry[0] != "fine_noise"
            ]
            training = [
                entry
                for entry in training
                if not entry[0] in {"stripes", "zone_plate", "checker", "disk", "glaze"}
            ]
        feature_matrix = np.concatenate([entry[1] for entry in training], axis=0)
        truth_vector = np.tile(truth_grid, len(training))
        feature_mean = feature_matrix.mean(axis=0)
        feature_std = np.maximum(feature_matrix.std(axis=0), 1e-6)
        z = (feature_matrix - feature_mean) / feature_std
        design = _polynomial_design(z)
        lhs = design.T @ design + ridge * np.eye(design.shape[1])
        coefficient = np.linalg.solve(lhs, design.T @ truth_vector)
        pattern_names = tuple(entry[0] for entry in training)
        pattern_predictions_list = []
        for _, pattern_features, _ in training:
            z_single = (pattern_features - feature_mean) / feature_std
            raw = _polynomial_design(z_single) @ coefficient
            pattern_predictions_list.append(np.clip(raw, 0.0, max_radius + 1.0))
        pattern_predictions = np.stack(pattern_predictions_list, axis=0)
        median_prediction = np.median(pattern_predictions, axis=0)
        median_bias = median_prediction - truth_grid
        invalid_intervals, reliable_range, monotonicity = _audit_calibration(
            truth_grid,
            pattern_predictions,
            median_prediction,
            median_bias,
            family=family,
        )
        models[family] = RegressionModel(
            family=family,
            coefficient=coefficient,
            feature_mean=feature_mean,
            feature_std=feature_std,
            truth_grid=truth_grid,
            pattern_predictions=pattern_predictions,
            pattern_names=pattern_names,
            median_prediction=median_prediction,
            median_bias=median_bias,
            invalid_intervals=invalid_intervals,
            reliable_range=reliable_range,
            monotonicity=monotonicity,
        )
        sample_count += int(feature_matrix.shape[0])
    if "generic" not in models:
        raise RuntimeError("calibration failed to produce a generic model")
    return CalibrationResult(models=models, sample_count=sample_count)


def _pattern_family(name: str) -> str:
    if name.startswith("foreground"):
        return "foreground"
    if name.startswith("glazed_subject") or name.startswith("subject"):
        return "subject"
    if name.startswith("background"):
        return "background"
    return "generic"


def _audit_calibration(
    truth_grid: np.ndarray,
    predictions: np.ndarray,
    median_prediction: np.ndarray,
    median_bias: np.ndarray,
    *,
    family: str = "generic",
) -> tuple[list[dict[str, Any]], tuple[float, float], dict[str, Any]]:
    first_difference = np.diff(median_prediction)
    violations = np.flatnonzero(first_difference < -0.015)
    slopes = np.gradient(median_prediction, truth_grid)
    std_prediction = np.std(predictions, axis=0)
    max_bias_abs = np.max(np.abs(median_bias))
    worst_bias_index = int(np.argmax(np.abs(median_bias)))
    unreliable_mask = np.zeros(truth_grid.shape, dtype=bool)
    reasons: list[str | None] = [None] * truth_grid.size
    for index, truth in enumerate(truth_grid):
        reason = None
        if index in set(violations.tolist()) or (
            index > 0 and median_prediction[index] < median_prediction[index - 1] - 0.015
        ):
            reason = "non_monotonic_calibration_response"
        elif abs(median_bias[index]) > (
            0.58 + 0.065 * truth if family != "generic" else 0.72 + 0.075 * truth
        ):
            reason = "calibration_bias_exceeds_tolerance"
        elif std_prediction[index] > (0.95 if family != "generic" else 1.25):
            reason = "cross_texture_dispersion_exceeds_tolerance"
        elif slopes[index] < (0.30 if family != "generic" else 0.32):
            reason = "calibration_slope_compressed"
        if reason is not None:
            unreliable_mask[index] = True
            reasons[index] = reason
    intervals: list[dict[str, Any]] = []
    index = 0
    while index < truth_grid.size:
        if not unreliable_mask[index]:
            index += 1
            continue
        start = index
        index_set = {reasons[index]}
        index += 1
        while index < truth_grid.size and unreliable_mask[index]:
            index_set.add(reasons[index])
            index += 1
        end = index - 1
        label = "calibration_failed"
        if {"calibration_bias_exceeds_tolerance", "calibration_slope_compressed"} & index_set:
            label = "calibration_failed"
        elif "non_monotonic_calibration_response" in index_set:
            label = "non_monotonic_calibration_response"
        elif "cross_texture_dispersion_exceeds_tolerance" in index_set:
            label = "cross_texture_dispersion_exceeds_tolerance"
        intervals.append(
            {
                "lower": float(truth_grid[start]),
                "upper": float(truth_grid[end] + 0.001),
                "reason": label,
                "truth_values": [float(value) for value in truth_grid[start : end + 1]],
            }
        )

    reliable_indices = np.flatnonzero(~unreliable_mask)
    if reliable_indices.size == 0:
        reliable_range = (0.0, 0.0)
    else:
        # Only the largest contiguous reliable run is used for synthesis.
        runs: list[tuple[int, int]] = []
        run_start = int(reliable_indices[0])
        previous = run_start
        for value in reliable_indices[1:]:
            value = int(value)
            if value == previous + 1:
                previous = value
                continue
            runs.append((run_start, previous))
            run_start = previous = value
        runs.append((run_start, previous))
        best = max(runs, key=lambda item: (item[1] - item[0], -item[0]))
        reliable_range = (float(truth_grid[best[0]]), float(truth_grid[best[1]]))
    monotonicity = {
        "strict": bool(violations.size == 0),
        "violation_count": int(violations.size),
        "max_negative_step": float(min(0.0, float(first_difference.min()))),
        "max_abs_bias": float(max_bias_abs),
        "bias_direction": _bias_direction(median_bias, truth_grid, worst_bias_index),
        "prediction_dispersion_max": float(np.max(std_prediction)),
    }
    return intervals, reliable_range, monotonicity


def _bias_direction(
    median_bias: np.ndarray, truth_grid: np.ndarray, worst_index: int
) -> str:
    low = float(np.mean(median_bias[truth_grid < 1.0])) if np.any(truth_grid < 1.0) else 0.0
    high = float(np.mean(median_bias[truth_grid > 3.5])) if np.any(truth_grid > 3.5) else 0.0
    if low < -0.15 and high < -0.15:
        return "underestimation (radius too small)"
    if low > 0.15 and high > 0.15:
        return "overestimation (radius too large)"
    if median_bias[worst_index] < 0.0:
        return "scale-dependent underestimation"
    if median_bias[worst_index] > 0.0:
        return "scale-dependent overestimation"
    return "balanced"

