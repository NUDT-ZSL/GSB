"""Independent full-sort reference implementation."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

import numpy as np

from .determinism import sample_index_from_cumulative, uniform_for_step


@dataclass(frozen=True)
class ReferenceCandidate:
    token: int
    logit: float
    probability: float
    cumulative: float


@dataclass(frozen=True)
class ReferenceResult:
    topk_indices: list[int]
    topk_values: list[float]
    candidates: list[ReferenceCandidate]
    cutoff_rank: int
    candidate_probability_sum: float
    probability_sum_error: float
    max_logit: float
    sample_token: int
    uniform_draw: float

    @property
    def candidate_tokens(self) -> list[int]:
        return [candidate.token for candidate in self.candidates]

    @property
    def cumulative(self) -> list[float]:
        return [candidate.cumulative for candidate in self.candidates]

    @property
    def probabilities(self) -> list[float]:
        return [candidate.probability for candidate in self.candidates]


def _full_sort_order(values: Sequence[float]) -> list[int]:
    return sorted(
        range(len(values)),
        key=lambda index: (-float(values[index]), index),
    )


def reference_order(values: Sequence[float]) -> list[int]:
    """Expose the reference ordering for diagnostics and tests."""

    return _full_sort_order(values)


def _full_softmax(values: Sequence[float]) -> tuple[list[float], float]:
    array = np.asarray(values, dtype=np.float64)
    max_logit = float(array.max())
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        exponentials = np.exp(array - max_logit)
    probabilities = exponentials / float(exponentials.sum())
    return probabilities.tolist(), max_logit


def reference_run(
    values: Sequence[float],
    k: int,
    p: float,
    seed: int,
    step_id: int,
) -> ReferenceResult:
    """Sort the complete vector, then perform softmax, truncation, and sampling."""

    order = _full_sort_order(values)
    topk_indices = order[:k]
    topk_values = [float(values[index]) for index in topk_indices]

    probabilities, max_logit = _full_softmax(values)
    selected_indices: list[int] = []
    selected_probabilities: list[float] = []
    cumulative = 0.0
    cutoff_rank = -1
    for rank, token in enumerate(order):
        probability = probabilities[token]
        selected_indices.append(token)
        selected_probabilities.append(probability)
        cumulative += probability
        if cumulative >= p:
            cutoff_rank = rank
            break
    if cutoff_rank < 0:
        cutoff_rank = len(selected_indices) - 1

    selected_sum = math.fsum(selected_probabilities)
    candidates: list[ReferenceCandidate] = []
    normalized_cumulative = 0.0
    for token, probability in zip(selected_indices, selected_probabilities):
        normalized = probability / selected_sum
        normalized_cumulative += normalized
        candidates.append(
            ReferenceCandidate(
                token=token,
                logit=float(values[token]),
                probability=normalized,
                cumulative=normalized_cumulative,
            )
        )

    candidate_sum = math.fsum(candidate.probability for candidate in candidates)
    uniform = uniform_for_step(seed, step_id)
    sample_index = sample_index_from_cumulative(
        [candidate.cumulative for candidate in candidates], uniform
    )
    return ReferenceResult(
        topk_indices=topk_indices,
        topk_values=topk_values,
        candidates=candidates,
        cutoff_rank=cutoff_rank,
        candidate_probability_sum=candidate_sum,
        probability_sum_error=abs(candidate_sum - 1.0),
        max_logit=max_logit,
        sample_token=candidates[sample_index].token,
        uniform_draw=uniform,
    )
