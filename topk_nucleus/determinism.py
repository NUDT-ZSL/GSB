"""Seed derivation and inverse-CDF sampling shared by both implementations."""

from __future__ import annotations

import numpy as np


def rng_for_step(base_seed: int, step_id: int) -> np.random.Generator:
    """Return a fresh, block-size-independent RNG for one decode step."""

    sequence = np.random.SeedSequence([int(base_seed), int(step_id)])
    return np.random.Generator(np.random.PCG64(sequence))


def uniform_for_step(base_seed: int, step_id: int) -> float:
    return float(rng_for_step(base_seed, step_id).random())


def sample_index_from_cumulative(
    cumulative: list[float] | tuple[float, ...],
    uniform: float,
) -> int:
    """Inverse-CDF sample from a nondecreasing cumulative sequence."""

    if not cumulative:
        raise ValueError("cumulative probabilities must not be empty")
    index = int(np.searchsorted(np.asarray(cumulative, dtype=np.float64), uniform, side="right"))
    return min(max(index, 0), len(cumulative) - 1)
