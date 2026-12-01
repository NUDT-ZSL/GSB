"""Evaluation metrics and reward-margin distribution summaries."""

from __future__ import annotations

from typing import Iterable, Sequence

import numpy as np

from .dpo import EvaluatedPair


QUANTILE_LEVELS = (0.10, 0.25, 0.50, 0.75, 0.90)


def preference_accuracy(pairs: Sequence[EvaluatedPair]) -> float:
    if not pairs:
        raise ValueError("cannot compute accuracy for an empty sample set")
    correct = sum(1 for pair in pairs if pair.terms.reward_margin > 0.0)
    return float(correct / len(pairs))


def reward_margin_summary(values: Iterable[float]) -> dict[str, object]:
    array = np.asarray(list(values), dtype=np.float64)
    if array.size == 0:
        raise ValueError("cannot summarize an empty reward-margin distribution")
    if not np.all(np.isfinite(array)):
        raise ValueError("reward margins contain non-finite values")
    quantiles = {
        f"{level:.2f}": float(np.quantile(array, level)) for level in QUANTILE_LEVELS
    }
    return {
        "count": int(array.size),
        "mean": float(np.mean(array)),
        "min": float(np.min(array)),
        "max": float(np.max(array)),
        "std": float(np.std(array)),
        "quantiles": quantiles,
    }


def margin_values(pairs: Sequence[EvaluatedPair]) -> list[float]:
    return [pair.terms.reward_margin for pair in pairs]
