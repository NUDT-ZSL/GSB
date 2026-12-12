from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass
class Stage:
    name: str
    capacity: float
    unit: str
    demand_per_second: float = 0.0
    demand_note: str = ""


@dataclass
class Capacity:
    raw: dict[str, Any]
    deadline_offset_s: float
    queue_capacity: int
    admission_max_rate: float
    admission_max_burst: int
    concurrency_levels: list[int]
    max_concurrency: int
    size_points_bytes: np.ndarray
    size_points_seconds: np.ndarray
    concurrency_points: np.ndarray
    concurrency_multipliers: np.ndarray
    jitter_fraction: float
    stages: list[Stage]
    entry_id: str
    bucket_s: float = 60.0
    source_files: list[str] = field(default_factory=list)

    def service_seconds(self, shard_bytes: np.ndarray, concurrency: int) -> np.ndarray:
        """Deterministic per-shard service time for a fixed concurrency level.

        The byte-size curve is interpolated in log2(byte) space and the
        concurrency multiplier is interpolated in log2(concurrency) space.
        A small hash-based jitter keeps the FIFO simulation from being a
        perfectly periodic fluid model while preserving the mean.
        """

        sizes = np.asarray(shard_bytes, dtype=np.float64)
        if self.size_points_bytes.size >= 2:
            base = np.interp(
                np.log2(np.maximum(sizes, 1.0)),
                np.log2(np.maximum(self.size_points_bytes, 1.0)),
                self.size_points_seconds,
            )
        else:
            base = sizes / (1024.0 * 1024.0)

        c = max(1, int(concurrency))
        if self.concurrency_points.size >= 2:
            factor = float(
                np.interp(
                    np.log2(float(c)),
                    np.log2(np.maximum(self.concurrency_points, 1.0)),
                    self.concurrency_multipliers,
                )
            )
        elif self.concurrency_points.size == 1:
            factor = float(self.concurrency_multipliers[0])
        else:
            factor = 1.0

        if self.jitter_fraction > 0:
            # Cheap deterministic hash; mean jitter is exactly zero over
            # the symmetric -1..1 integer range.
            idx = np.arange(sizes.size, dtype=np.uint64)
            h = (idx * np.uint64(2654435761) + np.uint64(0x9E3779B9)) & np.uint64(0xFFFFFFFF)
            jitter = 1.0 + self.jitter_fraction * (
                (h % np.uint64(2001)).astype(np.float64) - 1000.0
            ) / 1000.0
        else:
            jitter = 1.0
        return np.maximum(base * factor * jitter, 0.001)

    def mean_service_seconds(self, shard_bytes: np.ndarray, concurrency: int) -> float:
        return float(np.mean(self.service_seconds(shard_bytes, concurrency)))

    def throughput_per_s(self, shard_bytes: np.ndarray, concurrency: int) -> float:
        mean = self.mean_service_seconds(shard_bytes, concurrency)
        return float(concurrency) / max(mean, 1e-9)


@dataclass
class ShardData:
    core_ids: list[str]
    core_code: np.ndarray
    shard_no: np.ndarray
    shard_bytes: np.ndarray
    arrival_s: np.ndarray
    terminal_ids: list[str]
    terminal_code: np.ndarray
    retransmit: np.ndarray
    duplicate_reports: np.ndarray
    retransmit_reports: np.ndarray
    first_upload_s: np.ndarray
    last_upload_s: np.ndarray
    report_count: int
    report_bytes: int
    fingerprint: str
    source_files: list[str]
    origin_s: float = 0.0
    input_scale: str = ""

    @property
    def n(self) -> int:
        return int(self.arrival_s.size)

    @property
    def n_cores(self) -> int:
        return len(self.core_ids)

    @property
    def total_bytes(self) -> int:
        return int(self.shard_bytes.sum(dtype=np.int64))

    @property
    def upload_span_s(self) -> float:
        if self.n == 0:
            return 0.0
        return float(self.arrival_s.max() - self.arrival_s.min())


@dataclass
class ScenarioResult:
    name: str
    concurrency: int
    admission_rate: float
    admission_burst: int
    arrivals_s: np.ndarray
    admitted_s: np.ndarray
    starts_s: np.ndarray
    completions_s: np.ndarray
    waits_s: np.ndarray
    admission_delays_s: np.ndarray
    bucket_rows: list[dict[str, Any]]
    queue_peak: dict[str, Any]
    metrics: dict[str, Any]
    max_backlog: int
    max_queue: int
    max_concurrency: int
    overflow_buckets: int
    accounting_error: int


@dataclass
class PlanResult:
    capacity: Capacity
    data: ShardData
    recommended_concurrency: int
    concurrency_1_5x: int
    admission_rate: float
    admission_burst: int
    recommended_queue_capacity: int
    effective_queue_capacity: int
    scenarios: dict[str, ScenarioResult]
    checks: dict[str, Any]
    capacity_margin: dict[str, Any]
    resources: dict[str, Any]
    plan_record: dict[str, Any]
    infeasible_reason: str | None = None
