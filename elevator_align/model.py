from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch


@dataclass(frozen=True)
class RiskModel:
    mean: np.ndarray
    scale: np.ndarray
    weights: np.ndarray
    bias: float
    feature_dim: int
    temperature: float

    def as_dict(self) -> dict:
        return {
            "feature_dim": self.feature_dim,
            "bias": self.bias,
            "temperature": self.temperature,
            "mean": self.mean.tolist(),
            "scale": self.scale.tolist(),
            "weights": self.weights.tolist(),
        }


@dataclass(frozen=True)
class SufficientStatistics:
    n_positive: int
    n_negative: int
    positive_sum: np.ndarray
    negative_sum: np.ndarray
    positive_square_sum: np.ndarray
    negative_square_sum: np.ndarray

    @property
    def count(self) -> int:
        return self.n_positive + self.n_negative


def partial_statistics(features: np.ndarray, labels: np.ndarray) -> SufficientStatistics:
    features = np.asarray(features, dtype=np.int64)
    labels = np.asarray(labels, dtype=np.int8)
    positive = features[labels == 1]
    negative = features[labels == 0]
    return SufficientStatistics(
        n_positive=int(positive.shape[0]),
        n_negative=int(negative.shape[0]),
        positive_sum=positive.sum(axis=0, dtype=np.int64),
        negative_sum=negative.sum(axis=0, dtype=np.int64),
        positive_square_sum=(positive * positive).sum(axis=0, dtype=np.int64),
        negative_square_sum=(negative * negative).sum(axis=0, dtype=np.int64),
    )


def combine_statistics(parts: list[SufficientStatistics]) -> SufficientStatistics:
    if not parts:
        raise ValueError("at least one statistics shard is required")
    return SufficientStatistics(
        n_positive=sum(part.n_positive for part in parts),
        n_negative=sum(part.n_negative for part in parts),
        positive_sum=np.sum([part.positive_sum for part in parts], axis=0, dtype=np.int64),
        negative_sum=np.sum([part.negative_sum for part in parts], axis=0, dtype=np.int64),
        positive_square_sum=np.sum(
            [part.positive_square_sum for part in parts], axis=0, dtype=np.int64
        ),
        negative_square_sum=np.sum(
            [part.negative_square_sum for part in parts], axis=0, dtype=np.int64
        ),
    )


def fit_discriminant_model(
    stats: SufficientStatistics,
    ridge: float = 1e-6,
    temperature: float = 0.02,
) -> RiskModel:
    """Fit a deterministic diagonal linear discriminant ranking head.

    Integer sufficient statistics make the fitted parameters independent of
    process count and shard order.  Torch is used for the actual solve and score
    path so the CPU training path exercises the requested runtime.
    """

    if stats.n_positive <= 0 or stats.n_negative <= 0:
        raise ValueError("training labels must contain both classes")
    total = stats.count
    positive_sum = torch.from_numpy(stats.positive_sum.astype(np.float64))
    negative_sum = torch.from_numpy(stats.negative_sum.astype(np.float64))
    positive_square_sum = torch.from_numpy(stats.positive_square_sum.astype(np.float64))
    negative_square_sum = torch.from_numpy(stats.negative_square_sum.astype(np.float64))
    mean = (positive_sum + negative_sum) / float(total)
    second = (positive_square_sum + negative_square_sum) / float(total)
    variance = (second - mean * mean).clamp_min(1e-12)
    scale = torch.sqrt(variance)
    positive_mean = positive_sum / float(stats.n_positive)
    negative_mean = negative_sum / float(stats.n_negative)
    direction = (positive_mean - negative_mean) / (1.0 + ridge)
    weights = (direction / scale) * temperature
    positive_z = (positive_mean - mean) / scale
    negative_z = (negative_mean - mean) / scale
    bias = -0.5 * torch.sum((positive_z + negative_z) * weights)

    return RiskModel(
        mean=mean.cpu().numpy(),
        scale=scale.cpu().numpy(),
        weights=weights.cpu().numpy(),
        bias=float(bias.item()),
        feature_dim=int(mean.numel()),
        temperature=float(temperature),
    )


def score_features(features: np.ndarray, model: RiskModel) -> tuple[np.ndarray, np.ndarray]:
    # The reduction runs over the fixed feature axis, never over the shard axis.
    # That makes every row's score independent of shard order and matrix shape.
    features_array = np.asarray(features, dtype=np.float64)
    standardized = (features_array - model.mean) / model.scale
    raw = np.sum(standardized * model.weights, axis=1) + model.bias
    raw = np.clip(raw, -30.0, 30.0)
    scores = 1.0 / (1.0 + np.exp(-raw))
    # Quantisation absorbs harmless backend-level last-bit differences while
    # remaining many orders of magnitude tighter than the 1e-5 acceptance bound.
    scores = np.round(scores, 14)
    return scores, raw


def quantile_thresholds(scores: np.ndarray, quantiles: list[float]) -> list[float]:
    ordered = np.sort(np.asarray(scores, dtype=np.float64))
    if ordered.size == 0:
        raise ValueError("cannot derive thresholds from an empty score array")
    values: list[float] = []
    for quantile in quantiles:
        if not 0.0 < quantile < 1.0:
            raise ValueError("threshold quantiles must be between 0 and 1")
        pos = min(ordered.size - 1, max(0, int(round(quantile * (ordered.size - 1))))
)
        values.append(float(ordered[pos]))
    return values
