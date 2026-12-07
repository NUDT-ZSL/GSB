"""Stable seed derivation helpers.

Python's built-in ``hash`` is salted per process, so it must not be used for
replayable sample data, model distributions, or checkpoint reconstruction.
"""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np


def stable_u64(*parts: Any) -> int:
    payload = "\x1f".join(str(part) for part in parts).encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[:8], "big", signed=False)


def stable_unit(*parts: Any) -> float:
    payload = "\x1f".join(str(part) for part in parts).encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[8:16], "big", signed=False) / float(1 << 64)


def stable_index(length: int, *parts: Any) -> int:
    if length <= 0:
        raise ValueError("length must be positive")
    return stable_u64(*parts) % length


def stable_rng(*parts: Any) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(stable_u64(*parts)))

