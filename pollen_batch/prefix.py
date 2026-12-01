"""Serial reference and exact chunked masked prefix sums."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class PrefixRun:
    prefix: np.ndarray
    chunk_size: int
    block_count: int
    invalid_views_skipped: int


def serial_masked_prefix(counts: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Reference implementation: one IEEE-754 FP64 addition per view."""

    if counts.ndim != 1 or valid.ndim != 1 or counts.shape != valid.shape:
        raise ValueError("counts and valid must be one-dimensional arrays of equal length")
    n = counts.shape[0]
    result = np.empty(n, dtype=np.float64)
    accumulator = 0.0
    for index in range(n):
        if bool(valid[index]):
            accumulator = accumulator + float(counts[index])
        result[index] = accumulator
    return result


def chunked_masked_prefix(
    counts: np.ndarray,
    valid: np.ndarray,
    chunk_size: int,
) -> PrefixRun:
    """Compute a masked prefix sum in FP64 blocks.

    The previous valid accumulator is written into the first element of each
    block before ``cumsum``. This seed is what makes the block result follow
    exactly the same left-to-right FP64 addition sequence as the serial
    reference, independent of where the block boundaries fall.
    """

    if counts.ndim != 1 or valid.ndim != 1 or counts.shape != valid.shape:
        raise ValueError("counts and valid must be one-dimensional arrays of equal length")
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")

    n = counts.shape[0]
    result = np.empty(n, dtype=np.float64)
    if n == 0:
        return PrefixRun(
            prefix=result,
            chunk_size=chunk_size,
            block_count=0,
            invalid_views_skipped=0,
        )

    carry = 0.0
    block_count = 0
    for start in range(0, n, chunk_size):
        end = min(start + chunk_size, n)
        work = counts[start:end].astype(np.float64, copy=True)
        mask = valid[start:end]
        if not np.all(mask):
            work[~mask] = 0.0

        # Seeding the accumulator before the block scan is equivalent to
        # merging a previous-block offset, but avoids a second FP64 addition
        # that would introduce chunk-dependent rounding.
        work[0] = np.float64(carry) + work[0]
        np.cumsum(work, out=work)
        result[start:end] = work
        carry = float(work[-1])
        block_count += 1

    invalid_skipped = int(n - np.count_nonzero(valid))
    return PrefixRun(
        prefix=result,
        chunk_size=chunk_size,
        block_count=block_count,
        invalid_views_skipped=invalid_skipped,
    )
