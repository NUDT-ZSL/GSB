"""Deterministic, seedable random-number streams built only on NumPy.

Every stochastic component (data generation, split, weight init, batch
shuffling) draws from an explicitly created ``numpy.random.RandomState`` so a
full rerun with the same seed reproduces every number bit for bit.
"""

from __future__ import annotations

import numpy as np


def seed_state(seed: int, *tags: str) -> np.random.RandomState:
    """Derive an independent sub-stream from the master seed and named tags."""
    digest_seed = np.random.RandomState(seed).randint(0, 2**31 - 1)
    tag_sum = 0
    for tag in tags:
        tag_sum = (tag_sum * 1000003 ^ sum(ord(ch) for ch in tag)) % (2**31 - 1)
    return np.random.RandomState((digest_seed + tag_sum) % (2**31 - 1))


def serialize_state(state: np.random.RandomState) -> dict:
    _name, mt_key, pos, _has_gauss, _cached = state.get_state()
    return {"mt_key": mt_key.tolist(), "pos": int(pos)}


def restore_state(blob: dict) -> np.random.RandomState:
    state = np.random.RandomState(0)
    state.set_state(("MT19937", np.asarray(blob["mt_key"], dtype=np.uint32), int(blob["pos"]), 0, 0.0))
    return state

