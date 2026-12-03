"""Stable pseudo-random decisions that do not depend on process hash randomization."""

from __future__ import annotations

import hashlib
import math
from typing import Sequence

from .models import Interval


def stable_fraction(seed: int, *parts: object) -> float:
    payload = "|".join([str(seed), *(str(part) for part in parts)]).encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[:8], "big") / float(1 << 64)


def stable_digest(seed: int, *parts: object, length: int = 16) -> str:
    payload = "|".join([str(seed), *(str(part) for part in parts)]).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:length]


def select_variant(seed: int, key_parts: Sequence[object], variants: Sequence[int]) -> int:
    if not variants:
        raise ValueError("at least one variant is required")
    fraction = stable_fraction(seed, *key_parts, "variant")
    return int(math.floor(fraction * len(variants)))


def sample_interval(interval: Interval, seed: int, *key_parts: object) -> float:
    """Sample deterministically from a closed interval.

    Decisions use SHA-256 rather than ``random.Random`` so that adding unrelated
    elements does not perturb existing selections.
    """

    if interval.is_point:
        return float(interval.min)
    fraction = stable_fraction(seed, *key_parts, "sample", interval.min, interval.max)
    return interval.min + fraction * interval.width


def sample_count(interval: Interval, seed: int, *key_parts: object) -> int:
    low = int(math.ceil(interval.min - 1e-12))
    high = int(math.floor(interval.max + 1e-12))
    if low > high:
        low = high = int(round((interval.min + interval.max) / 2.0))
    if low == high:
        return low
    fraction = stable_fraction(seed, *key_parts, "count", low, high)
    return low + int(math.floor(fraction * (high - low + 1)))

