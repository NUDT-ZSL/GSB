from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

from .config import CLASS_NAMES
from .errors import BusinessError
from .records import SampleRecord


CLASS_TO_INDEX = {name: index for index, name in enumerate(CLASS_NAMES)}
INDEX_TO_CLASS = {index: name for name, index in CLASS_TO_INDEX.items()}


@dataclass
class EvaluationResult:
    loss: float
    accuracy: float
    recalls: dict[str, float]
    supports: dict[str, int]
    correct_counts: dict[str, int]
    per_sample_loss: dict[str, float]
    predictions: dict[str, str]


class SoftmaxClassifier:
    """A deterministic multinomial softmax classifier with SGD updates."""

    def __init__(
        self,
        feature_count: int,
        weights: np.ndarray | None = None,
        bias: np.ndarray | None = None,
    ) -> None:
        self.feature_count = feature_count
        self.weight = (
            np.zeros((feature_count, len(CLASS_NAMES),), dtype=np.float64)
            if weights is None
            else np.asarray(weights, dtype=np.float64).copy()
        )
        self.bias = (
            np.zeros(len(CLASS_NAMES), dtype=np.float64)
            if bias is None
            else np.asarray(bias, dtype=np.float64).copy()
        )
        expected_weight_shape = (feature_count, len(CLASS_NAMES))
        if self.weight.shape != expected_weight_shape:
            raise BusinessError(
                "E_MODEL_WEIGHT_DIM",
                "weight",
                "model weight shape is incompatible with feature and class dimensions",
                details={
                    "actual": list(self.weight.shape),
                    "expected": list(expected_weight_shape),
                },
            )
        if self.bias.shape != (len(CLASS_NAMES),):
            raise BusinessError(
                "E_MODEL_BIAS_DIM",
                "bias",
                "model bias shape is incompatible with class dimensions",
                details={
                    "actual": list(self.bias.shape),
                    "expected": [len(CLASS_NAMES)],
                },
            )

    @classmethod
    def initialize(cls, feature_count: int, seed: int) -> "SoftmaxClassifier":
        rng = np.random.default_rng(seed ^ 0x5A17C0DE)
        weight = rng.normal(0.0, 0.055, size=(feature_count, len(CLASS_NAMES)))
        bias = np.zeros(len(CLASS_NAMES), dtype=np.float64)
        return cls(feature_count, weight, bias)

    def clone(self) -> "SoftmaxClassifier":
        return SoftmaxClassifier(self.feature_count, self.weight, self.bias)

    def _matrices(
        self, samples: Sequence[SampleRecord]
    ) -> tuple[np.ndarray, np.ndarray]:
        x = np.asarray([sample.features for sample in samples], dtype=np.float64)
        y = np.asarray(
            [CLASS_TO_INDEX[sample.label] for sample in samples], dtype=np.int64
        )
        if x.ndim != 2 or x.shape[1] != self.feature_count:
            raise BusinessError(
                "E_SAMPLE_FEATURE_DIM",
                "features",
                "sample feature matrix does not match the model feature dimension",
                details={
                    "actual": list(x.shape),
                    "expected_feature_count": self.feature_count,
                },
            )
        return x, y

    def logits(self, x: np.ndarray) -> np.ndarray:
        return x @ self.weight + self.bias[None, :]

    def predict_proba(self, x: np.ndarray) -> np.ndarray:
        logits = self.logits(x)
        shifted = logits - np.max(logits, axis=1, keepdims=True)
        exp_values = np.exp(shifted)
        return exp_values / np.sum(exp_values, axis=1, keepdims=True)

    def predict(self, samples: Sequence[SampleRecord]) -> list[str]:
        x, _ = self._matrices(samples)
        probabilities = self.predict_proba(x)
        return [INDEX_TO_CLASS[int(index)] for index in np.argmax(probabilities, axis=1)]

    def loss_and_gradients(
        self,
        samples: Sequence[SampleRecord],
        class_weights: dict[str, float],
        *,
        l2_penalty: float,
        per_sample: bool = False,
    ) -> tuple[float, np.ndarray, np.ndarray, np.ndarray]:
        x, y = self._matrices(samples)
        probabilities = self.predict_proba(x)
        sample_class_weights = np.asarray(
            [class_weights[INDEX_TO_CLASS[int(index)]] for index in y],
            dtype=np.float64,
        )
        selected = probabilities[np.arange(len(y)), y]
        sample_losses = -np.log(np.maximum(selected, 1e-15))
        denominator = float(np.sum(sample_class_weights))
        weighted_loss = float(
            np.sum(sample_class_weights * sample_losses) / max(denominator, 1e-15)
        )
        regularization = 0.5 * l2_penalty * float(np.sum(self.weight * self.weight))
        loss = weighted_loss + regularization

        residual = probabilities.copy()
        residual[np.arange(len(y)), y] -= 1.0
        residual *= (sample_class_weights / max(denominator, 1e-15))[:, None]
        grad_weight = x.T @ residual + l2_penalty * self.weight
        grad_bias = np.sum(residual, axis=0)
        if per_sample:
            return loss, grad_weight, grad_bias, sample_losses
        return loss, grad_weight, grad_bias, sample_losses

    def train_batch(
        self,
        samples: Sequence[SampleRecord],
        class_weights: dict[str, float],
        *,
        learning_rate: float,
        l2_penalty: float,
    ) -> float:
        loss, grad_weight, grad_bias, _ = self.loss_and_gradients(
            samples, class_weights, l2_penalty=l2_penalty
        )
        self.weight -= learning_rate * grad_weight
        self.bias -= learning_rate * grad_bias
        return loss

    def evaluate(
        self,
        samples: Sequence[SampleRecord],
        class_weights: dict[str, float],
    ) -> EvaluationResult:
        _, _, _, sample_losses = self.loss_and_gradients(
            samples, class_weights, l2_penalty=0.0, per_sample=True
        )
        predictions = self.predict(samples)
        weight_values = np.asarray(
            [class_weights[sample.label] for sample in samples], dtype=np.float64
        )
        loss = float(
            np.sum(weight_values * sample_losses) / max(float(np.sum(weight_values)), 1e-15)
        )
        correct_counts = {name: 0 for name in CLASS_NAMES}
        supports = {name: 0 for name in CLASS_NAMES}
        per_sample_loss: dict[str, float] = {}
        prediction_map: dict[str, str] = {}
        for sample, prediction, sample_loss in zip(
            samples, predictions, sample_losses, strict=True
        ):
            supports[sample.label] += 1
            prediction_map[sample.sample_id] = prediction
            per_sample_loss[sample.sample_id] = float(sample_loss)
            if prediction == sample.label:
                correct_counts[sample.label] += 1
        recalls = {
            name: (
                float(correct_counts[name]) / float(supports[name])
                if supports[name]
                else 0.0
            )
            for name in CLASS_NAMES
        }
        accuracy = float(
            sum(correct_counts.values()) / max(len(samples), 1)
        )
        return EvaluationResult(
            loss=loss,
            accuracy=accuracy,
            recalls=recalls,
            supports=supports,
            correct_counts=correct_counts,
            per_sample_loss=per_sample_loss,
            predictions=prediction_map,
        )

    def state_dict(self) -> dict[str, np.ndarray]:
        return {"weight": self.weight.copy(), "bias": self.bias.copy()}


def balanced_class_weights(samples: Iterable[SampleRecord]) -> dict[str, float]:
    sample_list = list(samples)
    if not sample_list:
        raise BusinessError(
            "E_SAMPLE_EMPTY_BATCH",
            "samples",
            "class weights require at least one valid sample",
        )
    supports = {name: 0 for name in CLASS_NAMES}
    for sample in sample_list:
        supports[sample.label] += 1
    missing = [name for name, support in supports.items() if support == 0]
    if missing:
        raise BusinessError(
            "E_CLASS_WEIGHT_MISSING_CLASS",
            "label",
            "every declared defect class is required for class weighting",
            details={"missing_classes": missing},
        )
    total = len(sample_list)
    raw = {
        name: total / (len(CLASS_NAMES) * supports[name])
        for name in CLASS_NAMES
    }
    mean = sum(raw.values()) / len(CLASS_NAMES)
    return {name: float(value / mean) for name, value in raw.items()}
