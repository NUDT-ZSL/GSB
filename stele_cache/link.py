from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class LinkSample:
    sample_id: str
    logical_time_ms: int
    bandwidth_bps: float
    rtt_ms: float


class LinkTable:
    """Latest-at-or-before logical-time link samples and NumPy cost conversion."""

    def __init__(self, samples: list[dict[str, Any]]):
        ordered = sorted(samples, key=lambda row: int(row["logical_time_ms"]))
        self.samples: list[LinkSample] = [
            LinkSample(
                sample_id=str(row.get("sample_id", f"L{index:04d}")),
                logical_time_ms=int(row["logical_time_ms"]),
                bandwidth_bps=float(row["bandwidth_bps"]),
                rtt_ms=float(row["rtt_ms"]),
            )
            for index, row in enumerate(ordered)
        ]
        if not self.samples:
            raise ValueError("At least one link sample is required")
        self.times_ms = np.asarray([sample.logical_time_ms for sample in self.samples], dtype=np.int64)
        self.bandwidth_bps = np.asarray(
            [sample.bandwidth_bps for sample in self.samples], dtype=np.float64
        )
        self.rtt_ms = np.asarray([sample.rtt_ms for sample in self.samples], dtype=np.float64)
        if np.any(self.bandwidth_bps <= 0.0):
            raise ValueError("Link bandwidth must be positive")
        if np.any(self.rtt_ms < 0.0):
            raise ValueError("Link RTT must be non-negative")

    def asof_index(self, logical_time_ms: int) -> int:
        index = int(np.searchsorted(self.times_ms, np.int64(logical_time_ms), side="right") - 1)
        if index < 0:
            raise ValueError(
                f"No link sample at or before logical time {logical_time_ms}ms"
            )
        return index

    def asof(self, logical_time_ms: int) -> dict[str, Any]:
        index = self.asof_index(logical_time_ms)
        sample = self.samples[index]
        return {
            "sample_id": sample.sample_id,
            "logical_time_ms": sample.logical_time_ms,
            "bandwidth_bps": round(sample.bandwidth_bps, 6),
            "rtt_ms": round(sample.rtt_ms, 6),
            "asof_index": index,
            "later_sample_available": index + 1 < len(self.samples),
        }

    def estimated_latency_ms(
        self,
        length_bytes: int | np.ndarray,
        logical_time_ms: int,
    ) -> float | np.ndarray:
        index = self.asof_index(logical_time_ms)
        return estimate_fetch_latency_ms(
            length_bytes=length_bytes,
            bandwidth_bps=self.bandwidth_bps[index],
            rtt_ms=self.rtt_ms[index],
        )


def estimate_fetch_latency_ms(
    length_bytes: int | np.ndarray,
    bandwidth_bps: float | np.ndarray,
    rtt_ms: float | np.ndarray,
) -> float | np.ndarray:
    """Estimate one source fetch as one RTT plus byte/bandwidth transfer time."""
    lengths = np.asarray(length_bytes, dtype=np.float64)
    bandwidth = np.asarray(bandwidth_bps, dtype=np.float64)
    round_trip = np.asarray(rtt_ms, dtype=np.float64)
    if np.any(bandwidth <= 0.0):
        raise ValueError("Bandwidth must be positive for latency conversion")
    transfer_ms = lengths * 8.0 / bandwidth * 1000.0
    latency_ms = round_trip + transfer_ms
    if latency_ms.ndim == 0:
        return float(latency_ms)
    return latency_ms
