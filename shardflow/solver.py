from __future__ import annotations

import gc
import hashlib
import math
import time
from datetime import datetime, timezone
from typing import Any, Iterable

import numpy as np

from .model import Capacity, PlanResult, ScenarioResult, ShardData
from .simulation import simulate_scenario


COMPLETION_MIN = 0.995
WAIT_P95_MAX = 90.0
WAIT_MAX_MAX = 600.0
PEAK_COMPLETION_MIN = 0.97
PEAK_WAIT_P95_MAX = 240.0
SERVICE_INCREASE_MAX_PCT = 25.0


def _peak_per_second(values: np.ndarray) -> int:
    if values.size == 0:
        return 0
    bins = np.floor(values).astype(np.int64)
    bins -= bins.min()
    counts = np.bincount(bins)
    return int(counts.max()) if counts.size else 0


def _peak_1p5(data: ShardData) -> np.ndarray:
    return data.arrival_s / 1.5


def _admission_for(
    data: ShardData,
    capacity: Capacity,
    c0: int,
    c1: int,
    peak_arrivals: np.ndarray,
) -> tuple[float, int, dict[str, Any]]:
    peak_1s = _peak_per_second(peak_arrivals)
    avg_rate = data.n / max(data.upload_span_s, 1.0)
    throughput_1_5x = capacity.throughput_per_s(data.shard_bytes, c1)
    required = max(1.25 * peak_1s, 1.20 * throughput_1_5x, 2.0 * avg_rate, 1.0)
    rate = min(float(capacity.admission_max_rate), required)
    burst_need = max(int(math.ceil(rate * 2.0)), int(math.ceil(peak_1s * 2.0)), 100)
    burst = min(int(capacity.admission_max_burst), burst_need)
    info = {
        "peak_1s_offered_at_1_5x": int(peak_1s),
        "average_offered_per_s": round(avg_rate, 3),
        "throughput_at_1_5x_quota": round(throughput_1_5x, 3),
        "minimum_required_rate": round(required, 3),
        "declared_max_rate": float(capacity.admission_max_rate),
        "declared_max_burst": int(capacity.admission_max_burst),
        "rate_clamped_by_declaration": bool(required > capacity.admission_max_rate + 1e-9),
        "burst_clamped_by_declaration": bool(burst_need > capacity.admission_max_burst),
    }
    return float(rate), int(burst), info


def _scenario_check(
    result: ScenarioResult,
    completion_min: float,
    wait_p95_max: float,
    wait_max_max: float,
) -> dict[str, Any]:
    m = result.metrics
    checks = {
        "completion_ok": bool(m["completion_ratio"] + 1e-12 >= completion_min),
        "wait_p95_ok": bool(m["wait_p95_s"] <= wait_p95_max + 1e-12),
        "wait_max_ok": bool(m["wait_max_s"] <= wait_max_max + 1e-12),
        "no_overflow": bool(result.overflow_buckets == 0),
        "accounting_zero": bool(result.accounting_error == 0),
        "concurrency_bound_ok": bool(result.max_concurrency <= result.concurrency),
    }
    checks["ok"] = all(checks.values())
    return checks


def _metrics_for_record(result: ScenarioResult) -> dict[str, Any]:
    return {
        key: value
        for key, value in result.metrics.items()
        if key != "miss_indices" and not isinstance(value, np.ndarray)
    }


def _stage_margin(
    capacity: Capacity,
    data: ShardData,
    c0: int,
    c1: int,
    peak_1s: int,
) -> list[dict[str, Any]]:
    mean_bytes = float(data.shard_bytes.mean()) if data.n else 0.0
    rows: list[dict[str, Any]] = []
    for stage in capacity.stages:
        unit = stage.unit.lower()
        if any(word in unit for word in ("mbit", "mbps", "兆比特")):
            required = peak_1s * mean_bytes * 8.0 / 1_000_000.0
            basis = "peak_1s * mean_bytes * 8 / 1e6"
        elif any(word in unit for word in ("gbit", "gbps")):
            required = peak_1s * mean_bytes * 8.0 / 1_000_000_000.0
            basis = "peak_1s * mean_bytes * 8 / 1e9"
        elif any(word in unit for word in ("mib/s", "mb/s", "mibps", "磁盘", "disk")):
            required = peak_1s * mean_bytes / (1024.0 * 1024.0)
            basis = "peak_1s * mean_bytes / MiB"
        elif any(word in unit for word in ("worker", "cpu", "并发", "slot")):
            required = float(c1)
            basis = "1.5x plan concurrency"
        else:
            required = float(peak_1s)
            basis = "peak_1s"
        margin = None
        if stage.capacity > 0 and required > 0:
            margin = (stage.capacity / required - 1.0) * 100.0
        rows.append(
            {
                "name": stage.name,
                "capacity": stage.capacity,
                "unit": stage.unit,
                "required_estimate": round(required, 3),
                "required_basis": basis,
                "margin_pct": round(margin, 3) if margin is not None else None,
                "pass": bool(margin is None or margin >= 0),
            }
        )
    return rows


def _dedup_check(data: ShardData) -> dict[str, Any]:
    duplicates = int(data.duplicate_reports.sum())
    return {
        "reports": int(data.report_count),
        "unique_shards": int(data.n),
        "duplicate_reports_removed": duplicates,
        "identity_ok": bool(data.report_count - duplicates == data.n),
        "retransmit_reports": int(data.retransmit_reports.sum()),
    }


def evaluate_plan(
    data: ShardData,
    capacity: Capacity,
    c0: int,
    *,
    name_prefix: str = "",
    resources: dict[str, Any] | None = None,
) -> PlanResult:
    c0 = max(1, int(c0))
    c1 = int(math.ceil(c0 * 1.5))
    c1 = max(c1, c0 + 1)
    peak_arrivals = _peak_1p5(data)
    admission_rate, admission_burst, admission_info = _admission_for(
        data, capacity, c0, c1, peak_arrivals
    )
    durations_cache: dict[int, np.ndarray] = {}

    def durations_for(c: int) -> np.ndarray:
        if c not in durations_cache:
            durations_cache[c] = capacity.service_seconds(data.shard_bytes, c)
        return durations_cache[c]

    qcap = int(capacity.queue_capacity)
    scenarios: dict[str, ScenarioResult] = {}
    scenario_t0 = {
        "baseline_plan": (data.arrival_s, c0),
        "baseline_quota_1_5x": (data.arrival_s, c1),
        "peak_1_5x_plan": (peak_arrivals, c0),
        "peak_1_5x_quota_1_5x": (peak_arrivals, c1),
    }
    for name, (arrivals, c) in scenario_t0.items():
        scenarios[name] = simulate_scenario(
            data,
            capacity,
            arrivals,
            c,
            admission_rate,
            admission_burst,
            capacity.deadline_offset_s,
            name_prefix + name,
            qcap,
            durations_for(c),
        )
        gc.collect()

    baseline = scenarios["baseline_plan"]
    baseline_15 = scenarios["baseline_quota_1_5x"]
    peak = scenarios["peak_1_5x_plan"]
    peak_15 = scenarios["peak_1_5x_quota_1_5x"]

    service0 = float(np.mean(durations_for(c0)))
    service1 = float(np.mean(durations_for(c1)))
    service_increase = (service1 / service0 - 1.0) * 100.0 if service0 > 0 else 0.0

    checks: dict[str, Any] = {
        "baseline_plan": _scenario_check(baseline, COMPLETION_MIN, WAIT_P95_MAX, WAIT_MAX_MAX),
        "baseline_quota_1_5x": _scenario_check(baseline_15, COMPLETION_MIN, WAIT_P95_MAX, WAIT_MAX_MAX),
        "peak_1_5x_plan": _scenario_check(peak, PEAK_COMPLETION_MIN, PEAK_WAIT_P95_MAX, WAIT_MAX_MAX),
        "peak_1_5x_quota_1_5x": _scenario_check(peak_15, COMPLETION_MIN, WAIT_P95_MAX, WAIT_MAX_MAX),
        "service_increase_ok": bool(service_increase <= SERVICE_INCREASE_MAX_PCT + 1e-9),
        "declared_concurrency_ok": bool(
            c0 <= capacity.max_concurrency and c1 <= capacity.max_concurrency
        ),
        "dedup": _dedup_check(data),
    }
    checks["all_ok"] = bool(
        checks["baseline_plan"]["ok"]
        and checks["baseline_quota_1_5x"]["ok"]
        and checks["peak_1_5x_plan"]["ok"]
        and checks["peak_1_5x_quota_1_5x"]["ok"]
        and checks["service_increase_ok"]
        and checks["declared_concurrency_ok"]
        and checks["dedup"]["identity_ok"]
    )

    max_backlog_all = max(s.max_backlog for s in scenarios.values())
    recommended_queue = max(1024, int(math.ceil(max_backlog_all * 1.25)))
    effective_queue = min(int(capacity.queue_capacity), recommended_queue)
    declared_queue = int(capacity.queue_capacity)
    queue_margin = (
        (declared_queue / max_backlog_all - 1.0) * 100.0 if max_backlog_all > 0 else 100.0
    )
    plan_queue_margin = (
        (effective_queue / max_backlog_all - 1.0) * 100.0 if max_backlog_all > 0 else 100.0
    )
    peak_1s = int(admission_info["peak_1s_offered_at_1_5x"])
    throughput0 = capacity.throughput_per_s(data.shard_bytes, c0)
    throughput1 = capacity.throughput_per_s(data.shard_bytes, c1)
    offered_peak = int(baseline.metrics["offered_peak_1s"])
    capacity_margin = {
        "concurrency_vs_declared_max_pct": round((capacity.max_concurrency / c0 - 1.0) * 100.0, 3),
        "concurrency_1_5x_headroom_pct": round((capacity.max_concurrency / c1 - 1.0) * 100.0, 3),
        "admission_rate_vs_1_5x_peak_pct": round(
            (admission_rate / max(1, peak_1s) - 1.0) * 100.0, 3
        ),
        "admission_burst_vs_1_5x_peak_pct": round(
            (admission_burst / max(1, peak_1s) - 1.0) * 100.0, 3
        ),
        "service_throughput_plan_vs_1_5x_peak_pct": round(
            (throughput0 / max(1, peak_1s) - 1.0) * 100.0, 3
        ),
        "service_throughput_1_5x_vs_1_5x_peak_pct": round(
            (throughput1 / max(1, peak_1s) - 1.0) * 100.0, 3
        ),
        "queue_declared_vs_observed_max_backlog_pct": round(queue_margin, 3),
        "queue_plan_vs_observed_max_backlog_pct": round(plan_queue_margin, 3),
        "observed_peak_1s_baseline": offered_peak,
        "observed_peak_1s_1_5x": peak_1s,
        "declared_queue_capacity": declared_queue,
        "recommended_queue_capacity": effective_queue,
        "max_backlog_all_scenarios": int(max_backlog_all),
        "stages": _stage_margin(capacity, data, c0, c1, peak_1s),
    }

    plan_record: dict[str, Any] = {
        "schema_version": "shardflow.plan/1.0",
        "entry_id": capacity.entry_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": {
            "fingerprint": data.fingerprint,
            "capacity_fingerprint": hashlib.sha256(
                repr(sorted((str(k), str(v)) for k, v in capacity.raw.items())).encode("utf-8")
            ).hexdigest(),
            "source_files": data.source_files,
            "capacity_files": capacity.source_files,
            "input_scale": data.input_scale,
        },
        "conditions": {
            "unique_shards": int(data.n),
            "reports": int(data.report_count),
            "duplicate_reports_removed": int(data.report_count - data.n),
            "retransmit_reports": int(data.retransmit_reports.sum()),
            "cores": int(data.n_cores),
            "terminals": len(data.terminal_ids),
            "upload_span_s": round(float(data.upload_span_s), 3),
            "deadline_offset_s": round(float(capacity.deadline_offset_s), 3),
            "total_bytes": int(data.total_bytes),
            "mean_shard_bytes": round(float(data.shard_bytes.mean()), 3),
            "average_offered_per_s": round(data.n / max(data.upload_span_s, 1.0), 3),
            "peak_1s_baseline": int(offered_peak),
            "peak_1s_at_1_5x": int(peak_1s),
        },
        "recommendation": {
            "concurrency": c0,
            "concurrency_1_5x": c1,
            "declared_max_concurrency": int(capacity.max_concurrency),
            "admission_rate_per_s": admission_rate,
            "admission_burst": admission_burst,
            "recommended_queue_capacity": effective_queue,
            "declared_queue_capacity": declared_queue,
            "mean_service_s_at_plan": round(service0, 6),
            "mean_service_s_at_1_5x": round(service1, 6),
            "mean_service_increase_pct": round(service_increase, 3),
            "mean_service_increase_pct_at_1_0x": 0.0,
            "service_increase_limit_pct": SERVICE_INCREASE_MAX_PCT,
            "baseline_wait_max_s_at_1_0x": round(baseline.metrics["wait_max_s"], 3),
            "baseline_wait_max_s_at_1_5x": round(baseline_15.metrics["wait_max_s"], 3),
            "admission_sizing": admission_info,
        },
        "scenarios": {name: _metrics_for_record(s) for name, s in scenarios.items()},
        "checks": checks,
        "capacity_margin": capacity_margin,
        "resources": resources or {},
        "notes": [
            "duplicate identity is (core_id, shard_no); the last initiated report wins",
            "all times are seconds relative to the first upload origin",
            "peak 1.5x is simulated by compressing inter-arrival intervals by 1.5x",
            "quota 1.5x uses ceil(1.5 * recommended concurrency) and the declared service-time curve",
        ],
    }

    if checks["all_ok"]:
        infeasible = None
    else:
        failed = [
            name
            for name, item in checks.items()
            if isinstance(item, dict) and name != "dedup" and not item.get("ok", True)
        ]
        if not checks["service_increase_ok"]:
            failed.append("service_increase")
        if not checks["declared_concurrency_ok"]:
            failed.append("declared_concurrency")
        if not checks["dedup"]["identity_ok"]:
            failed.append("dedup")
        infeasible = "failed checks: " + ", ".join(failed)

    return PlanResult(
        capacity=capacity,
        data=data,
        recommended_concurrency=c0,
        concurrency_1_5x=c1,
        admission_rate=admission_rate,
        admission_burst=admission_burst,
        recommended_queue_capacity=effective_queue,
        effective_queue_capacity=effective_queue,
        scenarios=scenarios,
        checks=checks,
        capacity_margin=capacity_margin,
        resources=resources or {},
        plan_record=plan_record,
        infeasible_reason=infeasible,
    )


def _candidate_levels(capacity: Capacity) -> list[int]:
    levels = [
        c
        for c in capacity.concurrency_levels
        if 1 <= c <= capacity.max_concurrency and int(math.ceil(c * 1.5)) <= capacity.max_concurrency
    ]
    if not levels:
        levels = [max(1, min(capacity.max_concurrency, 8))]
    return sorted(set(levels))


def recommend_plan(
    data: ShardData,
    capacity: Capacity,
    *,
    levels: Iterable[int] | None = None,
    resources: dict[str, Any] | None = None,
) -> PlanResult:
    candidates = sorted(set(levels)) if levels is not None else _candidate_levels(capacity)
    if len(candidates) > 24:
        peak = _peak_per_second(_peak_1p5(data))
        scored = []
        for c in candidates:
            throughput = capacity.throughput_per_s(data.shard_bytes, c)
            scored.append((abs(math.log(max(throughput, 1e-9) / max(1.0, peak))), c))
        candidates = sorted(c for _, c in sorted(scored)[:20])
    best: PlanResult | None = None
    best_score: tuple[int, float] | None = None
    for c in candidates:
        result = evaluate_plan(data, capacity, c, resources=resources)
        score = (0 if result.checks["all_ok"] else 1, float(c))
        if best_score is None or score < best_score:
            best, best_score = result, score
        if result.checks["all_ok"]:
            return result
    assert best is not None
    return best


def recommend_common_plan(
    datasets: list[tuple[ShardData, Capacity]],
) -> tuple[int, list[PlanResult]]:
    """Find the smallest common quota that passes every supplied dataset."""

    if not datasets:
        raise ValueError("no datasets")
    level_sets = [set(_candidate_levels(cap)) for _, cap in datasets]
    common = sorted(set.intersection(*level_sets)) if level_sets else []
    if not common:
        common = sorted(
            c
            for c in set.union(*level_sets)
            if all(
                int(math.ceil(c * 1.5)) <= cap.max_concurrency
                for _, cap in datasets
            )
        )
    if len(common) > 20:
        # Keep the smallest and largest candidates plus an even sample; the
        # common quota must still be validated by a full scenario run.
        idx = np.linspace(0, len(common) - 1, 16).round().astype(int)
        common = sorted({common[int(i)] for i in idx})
    if not common:
        common = [max(1, min(cap.max_concurrency for _, cap in datasets) // 2)]
    best_c = common[0]
    best_results: list[PlanResult] = []
    best_failures: int | None = None
    for c in common:
        results = [evaluate_plan(data, cap, c) for data, cap in datasets]
        failures = sum(0 if r.checks["all_ok"] else 1 for r in results)
        if best_failures is None or failures < best_failures:
            best_c, best_results, best_failures = c, results, failures
        if failures == 0:
            return c, results
    return best_c, best_results
