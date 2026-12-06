"""Numerically stable hard-label and teacher-soft-label losses."""

from __future__ import annotations

from typing import Any

import numpy as np


_SOFT_EPSILON = 1.0e-12


def _as_2d_logits(logits: np.ndarray) -> np.ndarray:
    values = np.asarray(logits, dtype=np.float64)
    if values.ndim != 2:
        raise ValueError(f"logits must be 2-D [samples, classes], got shape {values.shape}")
    if not np.all(np.isfinite(values)):
        raise ValueError("logits contain NaN or infinity")
    return values


def softmax(logits: np.ndarray, axis: int = -1) -> np.ndarray:
    """Stable softmax."""
    values = np.asarray(logits, dtype=np.float64)
    shifted = values - np.max(values, axis=axis, keepdims=True)
    exponentiated = np.exp(shifted)
    return exponentiated / np.sum(exponentiated, axis=axis, keepdims=True)


def log_softmax(logits: np.ndarray, axis: int = -1) -> np.ndarray:
    """Stable log-softmax computed with log-sum-exp shifting."""
    values = np.asarray(logits, dtype=np.float64)
    shifted = values - np.max(values, axis=axis, keepdims=True)
    log_sum_exp = np.log(np.sum(np.exp(shifted), axis=axis, keepdims=True))
    return shifted - log_sum_exp


def cross_entropy(logits: np.ndarray, hard_labels: np.ndarray) -> float:
    """Mean hard-label cross entropy."""
    loss, _ = cross_entropy_with_grad(logits, hard_labels)
    return loss


def cross_entropy_with_grad(
    logits: np.ndarray,
    hard_labels: np.ndarray,
) -> tuple[float, np.ndarray]:
    """Mean CE and its gradient with respect to logits."""
    values = _as_2d_logits(logits)
    labels = np.asarray(hard_labels, dtype=np.int64)
    if labels.ndim != 1 or labels.shape[0] != values.shape[0]:
        raise ValueError("hard_labels must have shape [samples]")
    if np.any(labels < 0) or np.any(labels >= values.shape[1]):
        raise ValueError("hard label outside the class range")

    log_probabilities = log_softmax(values)
    losses = -log_probabilities[np.arange(values.shape[0]), labels]
    loss = float(np.mean(losses))
    probabilities = np.exp(log_probabilities)
    gradient = probabilities
    gradient[np.arange(values.shape[0]), labels] -= 1.0
    gradient /= values.shape[0]
    return loss, gradient


def temper_soft_targets(
    teacher_probabilities: np.ndarray,
    temperature: float,
    *,
    epsilon: float = _SOFT_EPSILON,
) -> tuple[np.ndarray, np.ndarray]:
    """Re-temper stored teacher probabilities and return stable log-targets.

    The fixed teacher vector in the dataset is treated as a probability
    distribution.  Its re-tempered target is

        q_T = softmax(log(teacher_probability) / T)

    using a stable log-softmax.  Zeros are clipped only to keep the logarithm
    finite; the resulting vector is normalized.
    """
    if not np.isfinite(temperature) or float(temperature) <= 0.0:
        raise ValueError("temperature must be a finite positive number")
    probabilities = np.asarray(teacher_probabilities, dtype=np.float64)
    if probabilities.ndim not in (1, 2):
        raise ValueError("teacher_probabilities must be 1-D or 2-D")
    if probabilities.shape[-1] == 0:
        raise ValueError("teacher_probabilities must contain at least one class")
    if not np.all(np.isfinite(probabilities)):
        raise ValueError("teacher soft labels contain NaN or infinity")
    if np.any(probabilities < 0.0):
        raise ValueError("teacher soft labels must be non-negative")

    original_shape = probabilities.shape
    flat = probabilities.reshape(-1, original_shape[-1])
    sums = flat.sum(axis=1, keepdims=True)
    if np.any(sums <= 0.0):
        raise ValueError("each teacher probability vector must have positive mass")
    flat = flat / sums
    log_probabilities = np.log(np.clip(flat, epsilon, None)) / float(temperature)
    log_targets = log_softmax(log_probabilities)
    targets = np.exp(log_targets)
    return targets.reshape(original_shape), log_targets.reshape(original_shape)


def soft_target_entropy(
    teacher_probabilities: np.ndarray,
    temperature: float,
) -> float:
    """Mean entropy of the re-tempered teacher target distribution."""
    targets, log_targets = temper_soft_targets(teacher_probabilities, temperature)
    entropy = -np.sum(targets * log_targets, axis=-1)
    return float(np.mean(entropy))


def kl_divergence(
    teacher_probabilities: np.ndarray,
    student_logits: np.ndarray,
    temperature: float,
) -> tuple[float, np.ndarray]:
    """Mean KL(teacher_T || student_T) and its gradient w.r.t. student logits."""
    values = _as_2d_logits(student_logits)
    targets, log_targets = temper_soft_targets(teacher_probabilities, temperature)
    if targets.shape != values.shape:
        raise ValueError(
            "teacher soft-label shape must match logits; "
            f"got {targets.shape} and {values.shape}"
        )

    # Standard temperature distillation: both the teacher target and the
    # student distribution are softened by the same temperature.
    student_log_probabilities = log_softmax(values / float(temperature))
    per_sample = np.sum(
        targets * (log_targets - student_log_probabilities), axis=-1
    )
    value = float(np.mean(per_sample))
    gradient = (
        np.exp(student_log_probabilities) - targets
    ) / (values.shape[0] * float(temperature))
    return value, gradient


def distillation_loss(
    student_logits: np.ndarray,
    hard_labels: np.ndarray,
    teacher_probabilities: np.ndarray,
    temperature: float,
    *,
    soft_weight: float = 1.0,
) -> dict[str, Any]:
    """Compute CE + T^2-weighted KL and the combined logit gradient.

    ``hard_loss`` and ``soft_loss`` are the actual scalar components in the
    student objective (soft loss already includes ``temperature**2`` and
    ``soft_weight``).  ``kl`` is the unscaled KL for diagnostics.
    """
    if not np.isfinite(soft_weight) or soft_weight < 0.0:
        raise ValueError("soft_weight must be a finite non-negative number")
    hard_loss, hard_gradient = cross_entropy_with_grad(student_logits, hard_labels)
    kl_value, kl_gradient = kl_divergence(
        teacher_probabilities, student_logits, temperature
    )
    temperature_scale = float(temperature) ** 2
    soft_loss = float(soft_weight) * temperature_scale * kl_value
    gradient = hard_gradient + float(soft_weight) * temperature_scale * kl_gradient
    return {
        "loss": hard_loss + soft_loss,
        "hard_loss": hard_loss,
        "soft_loss": soft_loss,
        "kl": kl_value,
        "temperature_scale": temperature_scale,
        "gradient": gradient,
    }
