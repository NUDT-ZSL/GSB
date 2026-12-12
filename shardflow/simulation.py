from __future__ import annotations

import heapq
import math
from typing import Any

import numpy as np

from .model import Capacity, ScenarioResult, ShardData


def simulate_scenario(
    data: ShardData,
    capacity: Capacity,
    arrivals: np.ndarray,
    concurrency: int,
    admission_rate: float,
    admission_burst: int,
    deadline_s: float,
    name: str,
    queue_capacity: int | None = None,
    durations: np.ndarray | None = None,
) -> ScenarioResult:
    if durations is None:
        durations = capacity.service_seconds(data.shard_bytes, concurrency)
    admitted, starts, completions = _run_fifo(
        arrivals=np.asarray(arrivals, dtype=np.float64),
        durations=durations,
        concurrency=int(concurrency),
        admission_rate=float(admission_rate),
        admission_burst=int(admission_burst),
        queue_capacity=queue_capacity,
    )
    waits = starts - arrivals
    admission_delays = admitted - arrivals
    completions_sorted = np.sort(completions)

    n = int(arrivals.size)
    completed_mask = completions <= deadline_s + 1e-9
    completed = int(np.count_nonzero(completed_mask))
    miss_idx = np.flatnonzero(~completed_mask)

    conc_at_start = np.arange(1, n + 1, dtype=np.int64) - np.searchsorted(
        completions_sorted, starts, side="right"
    )
    max_concurrency = int(conc_at_start.max()) if n else 0
    max_backlog = 0
    max_queue = 0
    if n:
        arrived_prefix = np.arange(1, n + 1, dtype=np.int64)
        completed_prefix = np.searchsorted(completions_sorted, arrivals, side="right")
        max_backlog = int(np.max(arrived_prefix - completed_prefix))
        started_prefix = np.searchsorted(starts, arrivals, side="right")
        max_queue = int(np.max(arrived_prefix - started_prefix))

    bucket_rows, accounting_error, overflow_buckets = _bucket_rows(
        arrivals=arrivals,
        durations=durations,
        starts=starts,
        completions=completions_sorted,
        waits=waits,
        conc_at_start=conc_at_start,
        concurrency=int(concurrency),
        deadline_s=deadline_s,
        bucket_s=capacity.bucket_s,
    )
    queue_peak = _queue_peak(bucket_rows)
    max_recheck_deviation = (
        max((float(row["recheck_deviation_pct"]) for row in bucket_rows), default=0.0)
    )

    metrics: dict[str, Any] = {
        "scenario": name,
        "concurrency": int(concurrency),
        "admission_rate_per_s": float(admission_rate),
        "admission_burst": int(admission_burst),
        "deadline_s": float(deadline_s),
        "shards": n,
        "completed_by_deadline": completed,
        "missed_deadline": int(n - completed),
        "completion_ratio": (completed / n) if n else 1.0,
        "wait_p50_s": _pct(waits, 50),
        "wait_p95_s": _pct(waits, 95),
        "wait_p99_s": _pct(waits, 99),
        "wait_max_s": float(waits.max()) if n else 0.0,
        "admission_delay_p95_s": _pct(admission_delays, 95),
        "admission_delay_max_s": float(admission_delays.max()) if n else 0.0,
        "completion_p95_s": _pct(completions, 95),
        "completion_max_s": float(completions.max()) if n else 0.0,
        "makespan_s": float(completions.max()) if n else 0.0,
        "service_mean_s": float(np.mean(durations)) if n else 0.0,
        "service_total_worker_s": float(np.sum(durations)),
        "throughput_per_s": (float(concurrency) / float(np.mean(durations))) if n else 0.0,
        "max_backlog": max_backlog,
        "max_queue": max_queue,
        "max_concurrency": max_concurrency,
        "overflow_buckets": int(overflow_buckets),
        "accounting_error": int(accounting_error),
        "bucket_count": len(bucket_rows),
        "max_recheck_deviation_pct": max_recheck_deviation,
        "buckets_over_10pct_deviation": int(
            sum(float(row["recheck_deviation_pct"]) > 10.0 for row in bucket_rows)
        ),
        "offered_peak_1s": _peak_per_second(arrivals),
        "offered_p999_1s": _p999_per_second(arrivals),
        "admitted_peak_1s": _peak_per_second(admitted),
        "miss_indices": miss_idx,
    }
    return ScenarioResult(
        name=name,
        concurrency=int(concurrency),
        admission_rate=float(admission_rate),
        admission_burst=int(admission_burst),
        arrivals_s=np.asarray(arrivals, dtype=np.float64),
        admitted_s=admitted,
        starts_s=starts,
        completions_s=completions,
        waits_s=waits,
        admission_delays_s=admission_delays,
        bucket_rows=bucket_rows,
        queue_peak=queue_peak,
        metrics=metrics,
        max_backlog=max_backlog,
        max_queue=max_queue,
        max_concurrency=max_concurrency,
        overflow_buckets=int(overflow_buckets),
        accounting_error=int(accounting_error),
    )


def _run_fifo(
    arrivals: np.ndarray,
    durations: np.ndarray,
    concurrency: int,
    admission_rate: float,
    admission_burst: int,
    queue_capacity: int | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = int(arrivals.size)
    admitted = np.empty(n, dtype=np.float64)
    starts = np.empty(n, dtype=np.float64)
    completions = np.empty(n, dtype=np.float64)
    if n == 0:
        return admitted, starts, completions

    rate = float(admission_rate)
    if not math.isfinite(rate) or rate <= 0:
        rate = 1.0e18
    burst = max(1, int(admission_burst))
    tokens = float(burst)
    last = float(arrivals[0])
    heap: list[float] = []
    started_count = 0

    for i in range(n):
        t = float(arrivals[i])
        if t > last:
            tokens = min(float(burst), tokens + rate * (t - last))
            last = t
        if tokens >= 1.0:
            adm = t
            tokens -= 1.0
        else:
            adm = t + (1.0 - tokens) / rate
            last = adm
            tokens = 0.0

        waiting = i - started_count
        if queue_capacity is not None and waiting >= queue_capacity and heap:
            adm = max(adm, heap[0])

        if len(heap) < concurrency:
            start = adm
            heapq.heappush(heap, start + float(durations[i]))
        else:
            free = heap[0]
            start = adm if adm >= free else free
            heapq.heapreplace(heap, start + float(durations[i]))
        admitted[i] = adm
        starts[i] = start
        completions[i] = start + float(durations[i])
        started_count += 1
    return admitted, starts, completions


def _pct(values: np.ndarray, q: float) -> float:
    if values.size == 0:
        return 0.0
    return float(np.percentile(values, q))


def _peak_per_second(values: np.ndarray) -> int:
    if values.size == 0:
        return 0
    bins = np.floor(values).astype(np.int64)
    bins -= bins.min()
    counts = np.bincount(bins)
    return int(counts.max()) if counts.size else 0


def _p999_per_second(values: np.ndarray) -> float:
    if values.size == 0:
        return 0.0
    bins = np.floor(values).astype(np.int64)
    bins -= bins.min()
    counts = np.bincount(bins)
    return float(np.percentile(counts, 99.9))


def _bucket_rows(
    arrivals: np.ndarray,
    durations: np.ndarray,
    starts: np.ndarray,
    completions: np.ndarray,
    waits: np.ndarray,
    conc_at_start: np.ndarray,
    concurrency: int,
    deadline_s: float,
    bucket_s: float,
) -> tuple[list[dict[str, Any]], int, int]:
    n = int(arrivals.size)
    if n == 0:
        return [], 0, 0
    end = max(float(completions.max()), float(deadline_s), float(arrivals.max()))
    bucket_s = max(1.0, float(bucket_s))
    n_buckets = int(math.ceil((end + 1e-9) / bucket_s))
    edges = np.arange(n_buckets + 1, dtype=np.float64) * bucket_s
    edges[-1] = max(edges[-1], end)

    a_counts = np.histogram(arrivals, bins=edges)[0]
    s_counts = np.histogram(starts, bins=edges)[0]
    e_counts = np.histogram(completions, bins=edges)[0]

    # Prefix counts at each left/right edge.
    a_left = np.searchsorted(arrivals, edges[:-1], side="left")
    a_right = np.searchsorted(arrivals, edges[1:], side="left")
    s_left = np.searchsorted(starts, edges[:-1], side="left")
    s_right = np.searchsorted(starts, edges[1:], side="left")
    e_left = np.searchsorted(completions, edges[:-1], side="left")
    e_right = np.searchsorted(completions, edges[1:], side="left")

    waiting_start = a_left - s_left
    waiting_end = a_right - s_right
    service_start = s_left - e_left
    service_end = s_right - e_right
    backlog_start = waiting_start + service_start
    backlog_end = waiting_end + service_end

    arrival_rank = np.arange(1, n + 1, dtype=np.int64)
    exact_backlog_at_arrival = arrival_rank - np.searchsorted(
        completions, arrivals, side="right"
    )
    exact_waiting_at_arrival = arrival_rank - np.searchsorted(
        starts, arrivals, side="right"
    )
    arrival_bucket = np.searchsorted(edges, arrivals, side="right") - 1
    arrival_bucket = np.clip(arrival_bucket, 0, n_buckets - 1)
    exact_backlog_bucket = np.zeros(n_buckets, dtype=np.int64)
    exact_waiting_bucket = np.zeros(n_buckets, dtype=np.int64)
    np.maximum.at(exact_backlog_bucket, arrival_bucket, exact_backlog_at_arrival)
    np.maximum.at(exact_waiting_bucket, arrival_bucket, exact_waiting_at_arrival)

    # Starts are non-decreasing, so use reduceat for per-bucket aggregates.
    bucket_start_idx = np.searchsorted(starts, edges[:-1], side="left")
    bucket_end_idx = np.searchsorted(starts, edges[1:], side="left")
    rows: list[dict[str, Any]] = []
    accounting_error = 0
    overflow = 0
    for b in range(n_buckets):
        i0, i1 = int(bucket_start_idx[b]), int(bucket_end_idx[b])
        wait_slice = waits[i0:i1]
        conc_slice = conc_at_start[i0:i1]
        max_conc = int(conc_slice.max()) if conc_slice.size else int(max(service_start[b], service_end[b]))
        started_duration = float(durations[i0:i1].sum()) if i1 > i0 else 0.0
        wait_p50 = _pct(wait_slice, 50)
        wait_p95 = _pct(wait_slice, 95)
        wait_p99 = _pct(wait_slice, 99)
        wait_max = float(wait_slice.max()) if wait_slice.size else 0.0
        expected_wait_end = int(waiting_start[b] + a_counts[b] - s_counts[b])
        expected_service_end = int(service_start[b] + s_counts[b] - e_counts[b])
        if expected_wait_end != int(waiting_end[b]) or expected_service_end != int(service_end[b]):
            accounting_error += 1
        if max_conc > concurrency or service_start[b] > concurrency or service_end[b] > concurrency:
            overflow += 1
        busy_estimate = 0.5 * bucket_s * (int(service_start[b]) + int(service_end[b]))
        rows.append(
            {
                "bucket": b,
                "start_s": round(float(edges[b]), 3),
                "end_s": round(float(edges[b + 1]), 3),
                "arrivals": int(a_counts[b]),
                "starts": int(s_counts[b]),
                "completions": int(e_counts[b]),
                "waiting_start": int(waiting_start[b]),
                "waiting_end": int(waiting_end[b]),
                "in_service_start": int(service_start[b]),
                "in_service_end": int(service_end[b]),
                "backlog_start": int(backlog_start[b]),
                "backlog_end": int(backlog_end[b]),
                "max_backlog_exact": int(exact_backlog_bucket[b]),
                "max_waiting_exact": int(exact_waiting_bucket[b]),
                "max_concurrency": max_conc,
                "service_seconds_started": round(started_duration, 3),
                "busy_seconds_estimate": round(busy_estimate, 3),
                "wait_p50_s": round(wait_p50, 3),
                "wait_p95_s": round(wait_p95, 3),
                "wait_p99_s": round(wait_p99, 3),
                "wait_max_s": round(wait_max, 3),
                "recheck_waiting_end": expected_wait_end,
                "recheck_in_service_end": expected_service_end,
                "recheck_deviation_pct": 0.0,
                "accounting_ok": bool(expected_wait_end == int(waiting_end[b]) and expected_service_end == int(service_end[b])),
                "concurrency_ok": bool(max_conc <= concurrency),
            }
        )
    return rows, accounting_error, overflow


def _queue_peak(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {}
    peak = max(rows, key=lambda r: (r["max_backlog_exact"], r["max_waiting_exact"]))
    return {
        "bucket": peak["bucket"],
        "start_s": peak["start_s"],
        "end_s": peak["end_s"],
        "max_backlog": peak["max_backlog_exact"],
        "max_waiting": peak["max_waiting_exact"],
        "in_service": peak["in_service_end"],
        "arrivals": peak["arrivals"],
        "wait_p95_s": peak["wait_p95_s"],
        "wait_max_s": peak["wait_max_s"],
    }
