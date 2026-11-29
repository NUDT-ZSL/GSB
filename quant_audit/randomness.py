"""Stable pseudo-random stream, independent of Python's random module."""

from __future__ import annotations

import math


MASK64 = (1 << 64) - 1


def mix_seed(seed: int, stream: int) -> int:
    value = (int(seed) & MASK64) ^ ((stream & MASK64) * 0x9E3779B97F4A7C15)
    value &= MASK64
    value ^= value >> 30
    value = (value * 0xBF58476D1CE4E5B9) & MASK64
    value ^= value >> 27
    value = (value * 0x94D049BB133111EB) & MASK64
    value ^= value >> 31
    return value & MASK64


class StableRNG:
    """SplitMix64 based generator with deterministic convenience methods."""

    def __init__(self, seed: int, stream: int = 0) -> None:
        self.state = mix_seed(seed, stream)

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK64
        value = self.state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & MASK64
        return (value ^ (value >> 31)) & MASK64

    def random(self) -> float:
        return self.next_u64() / float(1 << 64)

    def uniform(self, low: float, high: float) -> float:
        return low + (high - low) * self.random()

    def randint(self, low: int, high: int) -> int:
        if high < low:
            raise ValueError("high must be >= low")
        return low + (self.next_u64() % (high - low + 1))

    def choice(self, values: list):
        if not values:
            raise ValueError("cannot choose from an empty sequence")
        return values[self.next_u64() % len(values)]

    def gauss(self, mean: float = 0.0, sigma: float = 1.0) -> float:
        # Box-Muller, with a guard against log(0).
        u1 = max(self.random(), 2.0**-53)
        u2 = self.random()
        return mean + sigma * math.sqrt(-2.0 * math.log(u1)) * math.cos(
            2.0 * math.pi * u2
        )

