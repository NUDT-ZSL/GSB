"""Small deterministic PRNG used by sample generation.

The generator deliberately avoids process-global randomness and timestamp
salts.  SplitMix64 is stable across Python versions and produces the same
sequence for the same unsigned seed.
"""

from __future__ import annotations


class SplitMix64:
    _MASK = (1 << 64) - 1

    def __init__(self, seed: int) -> None:
        self.state = seed & self._MASK

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & self._MASK
        value = self.state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & self._MASK
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & self._MASK
        return (value ^ (value >> 31)) & self._MASK

    def uniform(self) -> float:
        return (self.next_u64() >> 11) * (1.0 / (1 << 53))

    def randint(self, minimum: int, maximum: int) -> int:
        if minimum > maximum:
            raise ValueError("minimum exceeds maximum")
        span = maximum - minimum + 1
        return minimum + int(self.uniform() * span)

    def weighted_choice(self, entries: list[tuple[str, float]]) -> str:
        total = sum(weight for _, weight in entries)
        if total <= 0:
            raise ValueError("weights must be positive")
        point = self.uniform() * total
        cumulative = 0.0
        for value, weight in entries:
            cumulative += weight
            if point < cumulative:
                return value
        return entries[-1][0]

