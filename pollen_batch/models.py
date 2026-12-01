"""Input and configuration models."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class SampleRecord:
    sample_id: str
    length: int
    counts: np.ndarray
    valid: np.ndarray
    source_index: int
    array_key: str


@dataclass(frozen=True)
class RunConfig:
    chunk_sizes: tuple[int, ...]
    memory_budgets_bytes: tuple[int, ...]
    segment_width: int
    fixed_overhead_bytes: int

    @property
    def min_chunk_size(self) -> int:
        return self.chunk_sizes[0]

    @property
    def max_chunk_size(self) -> int:
        return self.chunk_sizes[-1]
