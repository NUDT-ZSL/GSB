"""FP32 Welford row statistics with Chan block merging."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .errors import ERR_INPUT_DEGENERATE, ERR_INPUT_NONFINITE, BusinessError


CANONICAL_STAT_BLOCK_SIZE = 8


@dataclass(frozen=True)
class RowAnomaly:
    batch_index: int
    frame_index: int
    kinds: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": [self.batch_index, self.frame_index],
            "kinds": list(self.kinds),
        }


@dataclass
class RowStatistics:
    means: np.ndarray
    variances: np.ndarray
    mean_squares: np.ndarray
    counts: np.ndarray
    canonical_means: np.ndarray
    canonical_variances: np.ndarray
    canonical_mean_squares: np.ndarray
    canonical_block_size: int
    canonical_block_count: int
    chunk_size: int
    chunk_count: int
    anomalies: list[RowAnomaly]
    nonfinite_values: int
    working_rows: np.ndarray
    batch_size: int
    frame_count: int
    channels: int

    @property
    def rows(self) -> int:
        return self.batch_size * self.frame_count

    def summary(self) -> dict[str, Any]:
        counts = self.counts.astype(np.float64, copy=False)
        total_count = float(np.sum(counts))
        if total_count <= 0.0:
            global_mean = 0.0
            global_variance = 0.0
            global_mean_square = 0.0
        else:
            means = self.canonical_means.astype(np.float64, copy=False)
            variances = self.canonical_variances.astype(np.float64, copy=False)
            global_mean = float(np.sum(means * counts) / total_count)
            second_moment = float(
                np.sum((variances + means * means) * counts) / total_count
            )
            global_mean_square = second_moment
            global_variance = max(0.0, second_moment - global_mean * global_mean)

        affected = [item.to_dict() for item in self.anomalies]
        kind_counts: dict[str, int] = {}
        for item in self.anomalies:
            for kind in item.kinds:
                kind_counts[kind] = kind_counts.get(kind, 0) + 1

        return {
            "mean": global_mean,
            "variance": global_variance,
            "mean_square": global_mean_square,
            "chunk_count": self.chunk_count,
            "chunk_size": self.chunk_size,
            "canonical_stat_block_count": self.canonical_block_count,
            "canonical_stat_block_size": self.canonical_block_size,
            "chunk_invariance_canonicalized": True,
            "total_blocks": int(self.rows * self.chunk_count),
            "rows": self.rows,
            "channels": self.channels,
            "min_row_variance": float(np.min(self.canonical_variances))
            if self.rows
            else 0.0,
            "max_row_variance": float(np.max(self.canonical_variances))
            if self.rows
            else 0.0,
            "affected_row_count": len(self.anomalies),
            "affected_kind_counts": kind_counts,
            "affected_rows": affected,
            "nonfinite_value_count": self.nonfinite_values,
        }


def _welford_chunk(block: np.ndarray) -> tuple[int, np.float32, np.float32]:
    count = 0
    mean = np.float32(0.0)
    m2 = np.float32(0.0)
    for raw in block:
        value = np.float32(raw)
        count += 1
        delta = np.float32(value - mean)
        mean = np.float32(mean + np.float32(delta / np.float32(count)))
        delta_after = np.float32(value - mean)
        m2 = np.float32(m2 + np.float32(delta * delta_after))
    return count, mean, m2


def _row_blocks(
    row: np.ndarray, block_size: int
) -> tuple[int, np.float32, np.float32, int]:
    total_n = 0
    total_mean = np.float32(0.0)
    total_m2 = np.float32(0.0)
    block_count = 0
    for start in range(0, row.size, block_size):
        block = row[start : min(start + block_size, row.size)]
        n_b, mean_b, m2_b = _welford_chunk(block)
        total_n, total_mean, total_m2 = chan_merge(
            total_n, total_mean, total_m2, n_b, mean_b, m2_b
        )
        block_count += 1
    return total_n, total_mean, total_m2, block_count


def chan_merge(
    n_a: int,
    mean_a: np.float32,
    m2_a: np.float32,
    n_b: int,
    mean_b: np.float32,
    m2_b: np.float32,
) -> tuple[int, np.float32, np.float32]:
    """Merge two FP32 Welford blocks with the Chan parallel formula."""

    if n_a == 0:
        return n_b, mean_b, m2_b
    if n_b == 0:
        return n_a, mean_a, m2_a

    n_total = n_a + n_b
    n_total_f = np.float32(n_total)
    ratio_b = np.float32(np.float32(n_b) / n_total_f)
    delta = np.float32(mean_b - mean_a)
    mean = np.float32(mean_a + np.float32(ratio_b * delta))
    correction = np.float32(
        np.float32(delta * delta) * np.float32(np.float32(n_a) * ratio_b)
    )
    m2 = np.float32(np.float32(m2_a + m2_b) + correction)
    return n_total, mean, m2


def welford_chunk_statistics(values: Iterable[float], dtype: str = "layernorm") -> tuple[float, float]:
    """Small public helper mainly used by numerical tests."""

    array = np.asarray(list(values), dtype=np.float32)
    count, mean, m2 = _welford_chunk(array)
    if count == 0:
        return 0.0, 0.0
    variance = np.float32(m2 / np.float32(count))
    result = variance if dtype == "layernorm" else np.float32(variance + mean * mean)
    return float(mean), float(result)


def compute_row_statistics(
    values: np.ndarray,
    *,
    batch_size: int,
    frame_count: int,
    channels: int,
    chunk_size: int,
    anomaly_policy: str,
    near_zero_variance: float,
) -> RowStatistics:
    """Compute per-row mean/variance using FP32 Welford chunks.

    ``values`` must have shape [B, T, C] with C on the last axis.
    """

    rows = np.asarray(values, dtype=np.float32).reshape(batch_size * frame_count, channels)
    nonfinite_mask = ~np.isfinite(rows)
    nonfinite_values = int(np.count_nonzero(nonfinite_mask))
    nonfinite_rows = np.flatnonzero(np.any(nonfinite_mask, axis=1))

    if nonfinite_values and anomaly_policy == "strict":
        positions = [
            [int(row // frame_count), int(row % frame_count)]
            for row in nonfinite_rows[:64]
        ]
        raise BusinessError(
            ERR_INPUT_NONFINITE,
            "input contains NaN or Inf and anomaly_policy=strict",
            {
                "nonfinite_value_count": nonfinite_values,
                "affected_row_positions": positions,
            },
        )

    working_rows = rows
    if nonfinite_values:
        working_rows = rows.copy()
        working_rows[nonfinite_mask] = np.float32(0.0)

    means = np.empty(batch_size * frame_count, dtype=np.float32)
    variances = np.empty(batch_size * frame_count, dtype=np.float32)
    mean_squares = np.empty(batch_size * frame_count, dtype=np.float32)
    canonical_means = np.empty(batch_size * frame_count, dtype=np.float32)
    canonical_variances = np.empty(batch_size * frame_count, dtype=np.float32)
    canonical_mean_squares = np.empty(batch_size * frame_count, dtype=np.float32)
    counts = np.full(batch_size * frame_count, channels, dtype=np.int64)
    kind_map: dict[int, set[str]] = {}

    for row in nonfinite_rows:
        kind_map.setdefault(int(row), set()).add("nonfinite_input")

    chunk_count = math.ceil(channels / chunk_size)
    canonical_block_size = min(CANONICAL_STAT_BLOCK_SIZE, channels)
    canonical_block_count = math.ceil(channels / canonical_block_size)
    for row_index in range(batch_size * frame_count):
        row = working_rows[row_index]
        (
            canonical_n,
            canonical_mean,
            canonical_m2,
            _,
        ) = _row_blocks(row, canonical_block_size)

        if canonical_n == 0:
            mean = np.float32(0.0)
            variance = np.float32(0.0)
            second_moment = np.float32(0.0)
        else:
            inv_count = np.float32(1.0 / np.float32(canonical_n))
            mean = canonical_mean
            variance = np.float32(canonical_m2 * inv_count)
            if variance < np.float32(0.0):
                variance = np.float32(0.0)
            second_moment = np.float32(variance + mean * mean)

        means[row_index] = mean
        variances[row_index] = variance
        mean_squares[row_index] = second_moment
        counts[row_index] = canonical_n
        canonical_means[row_index] = mean
        canonical_variances[row_index] = variance
        canonical_mean_squares[row_index] = second_moment

        if not np.any(row):
            kind_map.setdefault(row_index, set()).add("all_zero_row")
        if variance <= np.float32(near_zero_variance):
            kind_map.setdefault(row_index, set()).add("near_zero_variance")

    anomalies = [
        RowAnomaly(
            batch_index=row_index // frame_count,
            frame_index=row_index % frame_count,
            kinds=tuple(sorted(kinds)),
        )
        for row_index, kinds in sorted(kind_map.items())
    ]

    if anomalies and anomaly_policy == "strict":
        first = anomalies[0]
        raise BusinessError(
            ERR_INPUT_DEGENERATE,
            "degenerate row detected and anomaly_policy=strict",
            {
                "first_affected_position": [first.batch_index, first.frame_index],
                "first_affected_kinds": list(first.kinds),
                "affected_row_count": len(anomalies),
            },
        )

    return RowStatistics(
        means=means,
        variances=variances,
        mean_squares=mean_squares,
        counts=counts,
        canonical_means=canonical_means,
        canonical_variances=canonical_variances,
        canonical_mean_squares=canonical_mean_squares,
        canonical_block_size=canonical_block_size,
        canonical_block_count=canonical_block_count,
        chunk_size=chunk_size,
        chunk_count=chunk_count,
        anomalies=anomalies,
        nonfinite_values=nonfinite_values,
        working_rows=working_rows,
        batch_size=batch_size,
        frame_count=frame_count,
        channels=channels,
    )
