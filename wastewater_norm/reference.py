"""Independent dense FP64 reference implementation using only NumPy."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class ReferenceResult:
    output: np.ndarray
    logsumexp: np.ndarray
    mean: np.ndarray
    variance: np.ndarray
    normalized: np.ndarray


def reference_stats(
    matrix: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Dense FP64 row mean, biased variance, and normalized values."""

    values = np.asarray(matrix, dtype=np.float64)
    mean = np.mean(values, axis=1, dtype=np.float64)
    centered = values - mean[:, None]
    variance = np.mean(centered * centered, axis=1, dtype=np.float64)
    return mean, variance, centered


def reference_layer_norm_softmax(
    matrix: np.ndarray,
    gamma: np.ndarray,
    beta: np.ndarray,
    eps: float = 1e-5,
) -> ReferenceResult:
    """Dense FP64 implementation independent of the fused kernel helpers."""

    values = np.asarray(matrix, dtype=np.float64)
    gamma64 = np.asarray(gamma, dtype=np.float64)
    beta64 = np.asarray(beta, dtype=np.float64)
    mean, variance, centered = reference_stats(values)
    inv_std = 1.0 / np.sqrt(variance + float(eps))
    normalized = centered * inv_std[:, None] * gamma64[None, :] + beta64[None, :]
    row_max = np.max(normalized, axis=1)
    exponentials = np.exp(normalized - row_max[:, None])
    denominator = np.sum(exponentials, axis=1, dtype=np.float64)
    output = exponentials / denominator[:, None]
    logsumexp = np.log(denominator) + row_max
    return ReferenceResult(
        output=output,
        logsumexp=logsumexp,
        mean=mean,
        variance=variance,
        normalized=normalized,
    )
