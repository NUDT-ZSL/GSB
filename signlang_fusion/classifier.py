"""Small sign-language sequence classification head and consistency checks."""

from __future__ import annotations

from typing import Any

import numpy as np

from .activations import softmax


def classification_probabilities(
    sequence: np.ndarray,
    weight: np.ndarray,
    bias: np.ndarray,
) -> np.ndarray:
    """Temporal mean pooling followed by a fixed FP32 linear classifier."""

    values = np.asarray(sequence, dtype=np.float32)
    if values.ndim != 3:
        raise ValueError("classifier input must be [batch, frames, channels]")
    weights = np.asarray(weight, dtype=np.float32)
    biases = np.asarray(bias, dtype=np.float32)
    if weights.shape[0] != values.shape[-1] or biases.shape != (weights.shape[1],):
        raise ValueError("classifier weight/bias shape does not match input channels")
    pooled = np.mean(values, axis=1, dtype=np.float32)
    logits = np.float32(pooled @ weights + biases)
    return softmax(logits)


def compare_classification(
    baseline_probabilities: np.ndarray,
    candidate_probabilities: np.ndarray,
    labels: np.ndarray,
) -> dict[str, Any]:
    baseline = np.asarray(baseline_probabilities, dtype=np.float32)
    candidate = np.asarray(candidate_probabilities, dtype=np.float32)
    targets = np.asarray(labels, dtype=np.int64)
    if baseline.shape != candidate.shape:
        raise ValueError("classifier probability arrays have different shapes")
    if targets.shape != (baseline.shape[0],):
        raise ValueError("labels must provide one class per sample")

    baseline_top1 = np.argmax(baseline, axis=1)
    candidate_top1 = np.argmax(candidate, axis=1)
    matches = baseline_top1 == candidate_top1
    probability_deviation = np.abs(candidate - baseline)
    return {
        "sample_count": int(baseline.shape[0]),
        "per_sample_top1_match": [bool(value) for value in matches],
        "agreement_rate": float(np.mean(matches)) if matches.size else 1.0,
        "matched_samples": int(np.count_nonzero(matches)),
        "max_probability_deviation": float(np.max(probability_deviation, initial=0.0)),
        "mean_probability_deviation": float(
            np.mean(probability_deviation, dtype=np.float64)
        )
        if probability_deviation.size
        else 0.0,
        "baseline_top1": baseline_top1.tolist(),
        "candidate_top1": candidate_top1.tolist(),
        "labels": targets.tolist(),
        "baseline_label_accuracy": float(np.mean(baseline_top1 == targets))
        if targets.size
        else 1.0,
        "candidate_label_accuracy": float(np.mean(candidate_top1 == targets))
        if targets.size
        else 1.0,
    }
