from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 20261207
    num_samples: int = 24
    min_length: int = 2
    max_length: int = 120
    vocab_size: int = 64
    embed_dim: int = 8
    repeat_prob: float = 0.45
    max_run: int = 6
    force_empty: int = 2
    force_singleton: int = 2
    grad_low: int = 1
    grad_high: int = 257
    wide_prob: float = 0.004
    wide_low: int = 66000
    wide_high: int = 70001
    chunk_min: int = 4
    chunk_max: int = 12
    shuffle_seed: int = 99173
    num_shuffles: int = 3

    def validate(self) -> None:
        if self.vocab_size <= 1:
            raise ValueError("vocab_size must be greater than 1")
        if self.embed_dim < 1:
            raise ValueError("embed_dim must be positive")
        if self.max_length < 1:
            raise ValueError("max_length must be positive")
        if not 0.0 <= self.repeat_prob <= 1.0:
            raise ValueError("repeat_prob must be in [0, 1]")
        if not 0.0 <= self.wide_prob <= 1.0:
            raise ValueError("wide_prob must be in [0, 1]")
        if self.grad_high <= self.grad_low:
            raise ValueError("grad_high must exceed grad_low")
        if self.wide_high <= self.wide_low:
            raise ValueError("wide_high must exceed wide_low")
        if self.chunk_max < self.chunk_min or self.chunk_min < 1:
            raise ValueError("invalid chunk size range")

    def to_dict(self) -> dict:
        return asdict(self)
