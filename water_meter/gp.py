"""Small, deterministic Gaussian-process models implemented with NumPy.

Classification is one-vs-rest Laplace GP classification.  All binary
classifiers share one RBF length-scale and signal variance, so the multiclass
model has one shared kernel parameter set.  Regression uses a linear mean plus
a rational-quadratic (long-term) and periodic (daily) covariance.
"""

from __future__ import annotations

import math
from statistics import NormalDist
from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np


def _sigmoid(values: np.ndarray) -> np.ndarray:
    values = np.clip(values, -60.0, 60.0)
    return 1.0 / (1.0 + np.exp(-values))


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=1, keepdims=True)
    exponential = np.exp(np.clip(shifted, -60.0, 60.0))
    return exponential / exponential.sum(axis=1, keepdims=True)


def _rbf_kernel(
    left: np.ndarray,
    right: np.ndarray,
    length_scale: float,
    signal_variance: float,
) -> np.ndarray:
    left_sq = np.sum(left * left, axis=1)[:, None]
    right_sq = np.sum(right * right, axis=1)[None, :]
    squared_distance = np.maximum(left_sq + right_sq - 2.0 * left @ right.T, 0.0)
    return signal_variance * np.exp(-0.5 * squared_distance / (length_scale**2))


@dataclass
class _BinaryLaplaceState:
    x: np.ndarray
    y: np.ndarray
    kernel: np.ndarray
    chol: np.ndarray
    alpha: np.ndarray
    w_sqrt: np.ndarray
    log_marginal: float


def _laplace_binary(
    kernel: np.ndarray,
    y01: np.ndarray,
    *,
    max_iterations: int = 30,
    tolerance: float = 1.0e-8,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float]:
    n = y01.size
    f = np.zeros(n, dtype=np.float64)
    identity = np.eye(n, dtype=np.float64)
    chol = np.linalg.cholesky(kernel + 1.0e-8 * identity)
    w_sqrt = np.ones(n, dtype=np.float64)
    alpha = np.zeros(n, dtype=np.float64)

    for _ in range(max_iterations):
        p = _sigmoid(f)
        weights = np.maximum(p * (1.0 - p), 1.0e-9)
        w_sqrt = np.sqrt(weights)
        b = weights * f + (y01 - p)
        middle = identity + (w_sqrt[:, None] * kernel) * w_sqrt[None, :]
        chol = np.linalg.cholesky(middle)
        weighted_kb = w_sqrt * (kernel @ b)
        tmp = np.linalg.solve(chol, weighted_kb)
        correction = np.linalg.solve(chol.T, tmp)
        alpha = b - w_sqrt * correction
        f_new = kernel @ alpha
        if float(np.max(np.abs(f_new - f))) < tolerance:
            f = f_new
            break
        f = f_new

    p = np.clip(_sigmoid(f), 1.0e-12, 1.0 - 1.0e-12)
    w_sqrt = np.sqrt(np.maximum(p * (1.0 - p), 1.0e-9))
    log_likelihood = float(
        np.sum(y01 * np.log(p) + (1.0 - y01) * np.log1p(-p))
    )
    log_marginal = (
        log_likelihood
        - 0.5 * float(f @ alpha)
        - float(np.sum(np.log(np.diag(chol))))
    )
    return f, chol, w_sqrt, alpha, log_marginal


class SharedKernelGPClassifier:
    """Balanced one-vs-rest Laplace GP classifier with a shared RBF kernel."""

    def __init__(
        self,
        *,
        max_per_class: int = 48,
        length_multipliers: Sequence[float] = (0.5, 1.0, 2.0, 4.0),
        signal_variances: Sequence[float] = (0.5, 1.0, 2.0),
        seed: int = 2026,
        temperature_candidates: Sequence[float] = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0),
    ) -> None:
        self.max_per_class = int(max_per_class)
        self.length_multipliers = tuple(float(value) for value in length_multipliers)
        self.signal_variances = tuple(float(value) for value in signal_variances)
        self.seed = int(seed)
        self.temperature_candidates = tuple(
            float(value) for value in temperature_candidates
        )
        self.classes_: np.ndarray | None = None
        self.length_scale_: float | None = None
        self.signal_variance_: float | None = None
        self.temperature_: float = 1.0
        self.states_: list[_BinaryLaplaceState] = []
        self.diagnostics: dict[str, Any] = {}

    @staticmethod
    def _median_distance(features: np.ndarray) -> float:
        if features.shape[0] > 120:
            indices = np.linspace(0, features.shape[0] - 1, 120, dtype=int)
            sample = features[indices]
        else:
            sample = features
        squared = (
            np.sum(sample * sample, axis=1)[:, None]
            + np.sum(sample * sample, axis=1)[None, :]
            - 2.0 * sample @ sample.T
        )
        tri = squared[np.triu_indices(sample.shape[0], k=1)]
        distances = np.sqrt(np.maximum(tri, 0.0))
        distances = distances[distances > 0.0]
        if distances.size == 0:
            return 1.0
        return max(float(np.median(distances)), 1.0e-6)

    def _binary_sets(
        self, features: np.ndarray, labels: np.ndarray
    ) -> list[tuple[np.ndarray, np.ndarray]]:
        rng = np.random.default_rng(self.seed + 17)
        sets: list[tuple[np.ndarray, np.ndarray]] = []
        all_indices = np.arange(features.shape[0])
        for class_index in range(len(self.classes_)):
            positives = all_indices[labels == class_index]
            negatives = all_indices[labels != class_index]
            rng.shuffle(positives)
            rng.shuffle(negatives)
            positives = positives[: self.max_per_class]
            negative_count = min(positives.size, negatives.size)
            negatives = negatives[:negative_count]
            indices = np.concatenate([positives, negatives])
            binary_y = np.concatenate(
                [np.ones(positives.size), np.zeros(negatives.size)]
            )
            sets.append((indices, binary_y))
        return sets

    def _fit_binary(
        self,
        x: np.ndarray,
        y01: np.ndarray,
        length_scale: float,
        signal_variance: float,
        *,
        return_state: bool,
    ) -> tuple[_BinaryLaplaceState | None, float]:
        kernel = _rbf_kernel(x, x, length_scale, signal_variance)
        kernel += np.eye(kernel.shape[0]) * 1.0e-6
        f, chol, w_sqrt, alpha, log_marginal = _laplace_binary(kernel, y01)
        if not return_state:
            return None, log_marginal
        return (
            _BinaryLaplaceState(
                x=x,
                y=y01,
                kernel=kernel,
                chol=chol,
                alpha=alpha,
                w_sqrt=w_sqrt,
                log_marginal=log_marginal,
            ),
            log_marginal,
        )

    def fit(self, features: np.ndarray, labels: np.ndarray) -> "SharedKernelGPClassifier":
        x = np.asarray(features, dtype=np.float64)
        y = np.asarray(labels, dtype=np.int64)
        if x.ndim != 2 or x.shape[0] != y.size:
            raise ValueError("features and labels have incompatible shapes")
        self.classes_ = np.unique(y)
        class_to_index = {value: index for index, value in enumerate(self.classes_)}
        encoded = np.asarray([class_to_index[int(value)] for value in y], dtype=np.int64)
        binary_sets = self._binary_sets(x, encoded)
        median_distance = self._median_distance(x)

        candidates: list[tuple[float, float, float]] = []
        for multiplier in self.length_multipliers:
            length_scale = median_distance * multiplier
            for signal_variance in self.signal_variances:
                total = 0.0
                for indices, binary_y in binary_sets:
                    _, log_marginal = self._fit_binary(
                        x[indices],
                        binary_y,
                        length_scale,
                        signal_variance,
                        return_state=False,
                    )
                    total += log_marginal
                candidates.append((total, length_scale, signal_variance))
        candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
        best_log_marginal, best_length, best_signal = candidates[0]
        self.length_scale_ = best_length
        self.signal_variance_ = best_signal

        states: list[_BinaryLaplaceState] = []
        class_log_marginals: list[float] = []
        for indices, binary_y in binary_sets:
            state, log_marginal = self._fit_binary(
                x[indices],
                binary_y,
                best_length,
                best_signal,
                return_state=True,
            )
            assert state is not None
            states.append(state)
            class_log_marginals.append(log_marginal)
        self.states_ = states
        calibration_logits = self._multiclass_logits(x)
        calibration_rows = np.arange(x.shape[0])
        best_temperature = 1.0
        best_nll = math.inf
        calibration_trace: list[dict[str, float]] = []
        for temperature in self.temperature_candidates:
            probability = _softmax(calibration_logits * temperature)
            nll = float(
                -np.mean(
                    np.log(
                        np.clip(
                            probability[calibration_rows, encoded],
                            1.0e-12,
                            1.0,
                        )
                    )
                )
            )
            calibration_trace.append(
                {"temperature": float(temperature), "negative_log_likelihood": nll}
            )
            if nll < best_nll - 1.0e-12:
                best_nll = nll
                best_temperature = float(temperature)
        self.temperature_ = best_temperature
        self.diagnostics = {
            "model": "shared-kernel one-vs-rest Laplace GP classification",
            "classes": [int(value) for value in self.classes_],
            "kernel": "RBF",
            "shared_length_scale": float(best_length),
            "shared_signal_variance": float(best_signal),
            "median_training_distance": float(median_distance),
            "total_log_marginal_likelihood": float(best_log_marginal),
            "class_log_marginal_likelihoods": class_log_marginals,
            "binary_training_sizes": [int(state.y.size) for state in states],
            "max_per_class": self.max_per_class,
            "multiclass_probability": "softmax of one-vs-rest GP logits",
            "temperature": float(self.temperature_),
            "calibration_negative_log_likelihood": float(best_nll),
            "calibration_trace": calibration_trace,
            "hyperparameter_candidates": [
                {
                    "length_scale": float(length),
                    "signal_variance": float(signal),
                    "total_log_marginal_likelihood": float(score),
                }
                for score, length, signal in candidates
            ],
        }
        return self

    def _binary_probability(self, state: _BinaryLaplaceState, x: np.ndarray) -> np.ndarray:
        kernel_cross = _rbf_kernel(
            state.x, x, self.length_scale_, self.signal_variance_
        )
        latent_mean = kernel_cross.T @ state.alpha
        solved = np.linalg.solve(state.chol, state.w_sqrt[:, None] * kernel_cross)
        latent_variance = np.maximum(
            self.signal_variance_ - np.sum(solved * solved, axis=0), 0.0
        )
        scaled_mean = latent_mean / np.sqrt(1.0 + math.pi * latent_variance / 8.0)
        return _sigmoid(scaled_mean)

    def _multiclass_logits(self, features: np.ndarray) -> np.ndarray:
        columns = []
        for state in self.states_:
            probability = np.clip(
                self._binary_probability(state, features), 1.0e-9, 1.0 - 1.0e-9
            )
            columns.append(np.log(probability / (1.0 - probability)))
        return np.column_stack(columns)

    def predict_proba(self, features: np.ndarray) -> np.ndarray:
        if not self.states_ or self.classes_ is None:
            raise RuntimeError("classifier has not been fitted")
        x = np.asarray(features, dtype=np.float64)
        return _softmax(self._multiclass_logits(x) * self.temperature_)


def validate_probability_vector(
    probabilities: Sequence[float],
    *,
    n_classes: int = 10,
    tolerance: float = 1.0e-6,
) -> tuple[bool, str | None]:
    try:
        values = np.asarray(probabilities, dtype=np.float64)
    except (TypeError, ValueError):
        return False, "probability vector is not numeric"
    if values.shape != (n_classes,):
        return False, f"probability vector must contain {n_classes} classes"
    if not np.all(np.isfinite(values)):
        return False, "probability vector contains NaN or infinity"
    if np.any(values < 0.0) or np.any(values > 1.0):
        return False, "probability vector has values outside [0, 1]"
    if abs(float(values.sum()) - 1.0) > tolerance:
        return False, "probability vector does not sum to one"
    return True, None


def category_entropy(probabilities: Sequence[float]) -> float:
    values = np.asarray(probabilities, dtype=np.float64)
    positive = values[values > 0.0]
    return float(-np.sum(positive * np.log(positive)))


def credible_category_interval(
    probabilities: Sequence[float],
    *,
    coverage: float = 0.90,
) -> dict[str, Any]:
    """Smallest contiguous class interval carrying the requested probability mass."""

    values = np.asarray(probabilities, dtype=np.float64)
    best: tuple[int, int, float] | None = None
    for lower in range(values.size):
        mass = 0.0
        for upper in range(lower, values.size):
            mass += float(values[upper])
            if mass + 1.0e-15 < coverage:
                continue
            candidate = (lower, upper, mass)
            if best is None:
                best = candidate
            else:
                best_width = best[1] - best[0]
                candidate_width = upper - lower
                if candidate_width < best_width or (
                    candidate_width == best_width and mass > best[2]
                ):
                    best = candidate
            break
    if best is None:
        best = (0, int(values.size - 1), float(values.sum()))
    lower, upper, mass = best
    return {
        "lower": lower,
        "upper": upper,
        "mass": float(mass),
        "classes": list(range(lower, upper + 1)),
    }


def credible_category_set(
    probabilities: Sequence[float],
    *,
    coverage: float = 0.90,
) -> dict[str, Any]:
    values = np.asarray(probabilities, dtype=np.float64)
    order = np.argsort(-values, kind="stable")
    selected: list[int] = []
    mass = 0.0
    for index in order:
        selected.append(int(index))
        mass += float(values[index])
        if mass + 1.0e-15 >= coverage:
            break
    return {"classes": sorted(selected), "mass": float(mass)}


def _shortest_pmf_interval(pmf: np.ndarray, coverage: float) -> tuple[int, int, float]:
    left = 0
    mass = 0.0
    best: tuple[int, int, float] | None = None
    for right in range(pmf.size):
        mass += float(pmf[right])
        while left <= right and mass - float(pmf[left]) >= coverage - 1.0e-15:
            mass -= float(pmf[left])
            left += 1
        if mass + 1.0e-15 < coverage:
            continue
        candidate = (left, right, mass)
        if best is None:
            best = candidate
            continue
        best_width = best[1] - best[0]
        candidate_width = right - left
        if candidate_width < best_width or (
            candidate_width == best_width and mass > best[2]
        ):
            best = candidate
    if best is None:
        return 0, int(pmf.size - 1), float(pmf.sum())
    return best


def reading_distribution(
    probability_vectors: np.ndarray,
    n_digits: int,
) -> np.ndarray:
    values = np.asarray(probability_vectors, dtype=np.float64)
    if values.shape != (n_digits, 10):
        raise ValueError("reading probability matrix must have shape (n_digits, 10)")
    distribution = np.asarray([1.0], dtype=np.float64)
    for position in range(n_digits):
        weight = 10 ** (n_digits - position - 1)
        updated = np.zeros(distribution.size + 9 * weight, dtype=np.float64)
        for digit in range(10):
            start = digit * weight
            updated[start : start + distribution.size] += (
                distribution * values[position, digit]
            )
        distribution = updated
    total = float(distribution.sum())
    if total <= 0.0 or not np.isfinite(total):
        raise ValueError("invalid reading probability distribution")
    return distribution / total


def reading_summary(
    probability_vectors: np.ndarray,
    n_digits: int,
    *,
    coverage: float = 0.95,
) -> dict[str, Any]:
    values = np.asarray(probability_vectors, dtype=np.float64)
    if values.shape != (n_digits, 10):
        raise ValueError("reading probability matrix must have shape (n_digits, 10)")
    if n_digits <= 6:
        pmf = reading_distribution(values, n_digits)
        support = np.arange(pmf.size, dtype=np.float64)
        mean = float(np.dot(support, pmf))
        variance = float(np.dot((support - mean) ** 2, pmf))
        lower, upper, mass = _shortest_pmf_interval(pmf, coverage)
        mode = int(np.argmax(pmf))
        method = "exact discrete readout distribution"
    else:
        weights = np.asarray(
            [10 ** (n_digits - position - 1) for position in range(n_digits)],
            dtype=np.float64,
        )
        digit_mean = values @ np.arange(10, dtype=np.float64)
        digit_var = values @ (np.arange(10, dtype=np.float64) ** 2) - digit_mean**2
        mean = float(np.dot(weights, digit_mean))
        variance = float(np.dot(weights**2, np.maximum(digit_var, 0.0)))
        z = NormalDist().inv_cdf((1.0 + coverage) / 2.0)
        lower = max(0, int(math.floor(mean - z * math.sqrt(variance))))
        upper = min(10**n_digits - 1, int(math.ceil(mean + z * math.sqrt(variance))))
        mass = coverage
        mode = int(round(mean))
        method = "independent-digit normal approximation"
    return {
        "expected": float(mean),
        "std": float(math.sqrt(max(variance, 0.0))),
        "interval_lower": int(lower),
        "interval_upper": int(upper),
        "interval_mass": float(mass),
        "coverage": float(coverage),
        "mode": int(mode),
        "method": method,
    }
