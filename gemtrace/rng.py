"""Deterministic randomness for the Monte Carlo kernel.

Reproducibility contract
-------------------------
Every stochastic draw in GemTrace comes from :func:`splitmix64` streams that
are a pure function of the fixed integer seed and a stable index.  The kernel
never imports ``random`` or uses ``numpy.random`` global state, so replaying
the same seed/parameters yields byte-identical reports on any machine.
"""
from __future__ import annotations

import numpy as np

UINT64_MASK = np.uint64(0xFFFFFFFFFFFFFFFF)
GOLDEN_GAMMA = np.uint64(0x9E3779B97F4A7C15)
SPLITMIX_C1 = np.uint64(0xBF58476D1CE4E5B9)
SPLITMIX_C2 = np.uint64(0x94D049BB133111EB)
TWO_POW_53 = float(1 << 53)


def splitmix64_scalar(state: int) -> int:
    """SplitMix64 finalizer for a single integer state."""
    x = (int(state) + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
    z = x
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    return (z ^ (z >> 31)) & 0xFFFFFFFFFFFFFFFF


def splitmix64_array(states: np.ndarray) -> np.ndarray:
    """Vectorized SplitMix64 finalizer on a uint64 array (overflow wraps)."""
    x = np.asarray(states, dtype=np.uint64) + GOLDEN_GAMMA
    z = x
    z = (z ^ (z >> np.uint64(30))) * SPLITMIX_C1
    z = (z ^ (z >> np.uint64(27))) * SPLITMIX_C2
    return z ^ (z >> np.uint64(31))


def uniform01(states: np.ndarray) -> np.ndarray:
    """Map SplitMix64 outputs to float64 uniforms in ``[0, 1)`` (53 bits)."""
    hashed = splitmix64_array(np.asarray(states, dtype=np.uint64))
    return (hashed >> np.uint64(11)).astype(np.float64) / TWO_POW_53


def stream_states(seed: int, ids: np.ndarray | int, tag: int = 0) -> np.ndarray:
    """Build independent uint64 stream states for ``ids`` and a draw ``tag``.

    The mixing constants are fixed; ``tag`` separates different draw dimensions
    for the same sample id without consuming a mutable RNG stream.
    """
    ids_arr = np.asarray(ids, dtype=np.int64).astype(np.uint64)
    tag_mix = (int(tag) * 0x91E10DA5C79E7B4D) & 0xFFFFFFFFFFFFFFFF
    return (
        np.uint64(int(seed) & 0xFFFFFFFFFFFFFFFF)
        + ids_arr * GOLDEN_GAMMA
        + np.uint64(tag_mix)
    )


def seeded_uniform(seed: int, ids: np.ndarray, tag: int) -> np.ndarray:
    """Deterministic uniform ``[0,1)`` draw for each sample ``id``/``tag``."""
    return uniform01(stream_states(seed, ids, tag))
