"""按实例 x 逻辑时段汇总并发占用、排队长度与处理耗时，并定位容量瓶颈。

所有峰值均可由逐请求记录独立复核：
- 并发占用峰值 = 处理区间 [start_ms, finish_ms) 在时段内的最大重叠数
- 排队峰值     = 排队区间 [arrival_ms, start_ms) 在时段内的最大重叠数
- 耗时统计     = 时段内到达且被处理请求的 latency/service 分位数
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .util import percentile


def _peak_overlap(intervals: list[tuple[int, int]], lo: int, hi: int) -> int:
    events: list[tuple[int, int]] = []
    for start, end in intervals:
        clipped_start = max(start, lo)
        clipped_end = min(end, hi)
        if clipped_end <= clipped_start:
            continue
        events.append((clipped_start, 1))
        events.append((clipped_end, -1))
    events.sort(key=lambda item: (item[0], item[1]))
    current = peak = 0
    for _time, delta in events:
        current += delta
        if current > peak:
            peak = current
    return peak


def _latency_stats(values: list[int]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "avg_ms": None, "p50_ms": None, "p95_ms": None,
                "p99_ms": None, "max_ms": None, "sum_ms": 0}
    ordered = sorted(values)
    return {
        "count": len(values),
        "avg_ms": round(sum(values) / len(values), 2),
        "p50_ms": percentile(ordered, 0.50),
        "p95_ms": percentile(ordered, 0.95),
        "p99_ms": percentile(ordered, 0.99),
        "max_ms": ordered[-1],
        "sum_ms": sum(values),
    }


def compute_capacity(records: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    cap_cfg = config["capacity"]
    window_ms = int(cap_cfg["window_ms"])
    queue_warn = int(cap_cfg["queue_warn"])
    latency_warn_ms = float(cap_cfg["latency_warn_ms"])
    workers_by_instance = {inst["id"]: int(inst["workers"]) for inst in config["shadow_instances"]}
    labels = {inst["id"]: inst.get("label", inst["id"]) for inst in config["shadow_instances"]}

    active_intervals: dict[str, list[tuple[int, int]]] = defaultdict(list)
    queue_intervals: dict[str, list[tuple[int, int]]] = defaultdict(list)
    bucket_records: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    instance_all_latency: dict[str, list[int]] = defaultdict(list)
    instance_all_service: dict[str, list[int]] = defaultdict(list)
    instance_status: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for record in records:
        instance = record["route"].get("target_instance")
        if instance is None or instance not in workers_by_instance:
            continue
        result = record["result"]
        arrival = int(record["arrival_ms"])
        bucket = arrival // window_ms
        bucket_records[(instance, bucket)].append(record)
        instance_status[instance][result["status"]] += 1
        if result["status"] in ("ok", "degraded", "error") and result.get("start_ms") is not None:
            active_intervals[instance].append((int(result["start_ms"]), int(result["finish_ms"])))
            instance_all_latency[instance].append(int(result["latency_ms"]))
            instance_all_service[instance].append(int(result["service_ms"]))
            if int(result["queue_wait_ms"]) > 0:
                queue_intervals[instance].append((arrival, int(result["start_ms"])))

    cells: list[dict[str, Any]] = []
    for (instance, bucket), bucket_recs in sorted(bucket_records.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        lo = bucket * window_ms
        hi = (bucket + 1) * window_ms
        concurrency_peak = _peak_overlap(active_intervals.get(instance, []), lo, hi)
        queue_peak = _peak_overlap(queue_intervals.get(instance, []), lo, hi)
        processed = [r for r in bucket_recs
                     if r["result"]["status"] in ("ok", "degraded", "error")]
        latency_values = [int(r["result"]["latency_ms"]) for r in processed]
        service_values = [int(r["result"]["service_ms"]) for r in processed]
        latency_stats = _latency_stats(latency_values)
        service_stats = _latency_stats(service_values)
        status_counts: dict[str, int] = defaultdict(int)
        for rec in bucket_recs:
            status_counts[rec["result"]["status"]] += 1
        reasons = []
        workers = workers_by_instance[instance]
        if queue_peak >= queue_warn:
            reasons.append(f"排队峰值 {queue_peak} >= 排队告警阈值 {queue_warn}")
        if latency_stats["p95_ms"] is not None and latency_stats["p95_ms"] >= latency_warn_ms:
            reasons.append(f"p95 处理耗时 {latency_stats['p95_ms']}ms >= 耗时告警阈值 {int(latency_warn_ms)}ms")
        saturated = concurrency_peak >= workers
        if saturated and queue_peak > 0:
            reasons.append(f"并发峰值 {concurrency_peak} >= workers {workers}（槽位饱和且出现排队积压）")
        cells.append({
            "instance": instance,
            "instance_label": labels.get(instance, instance),
            "workers": workers,
            "window_index": bucket,
            "window_start_ms": lo,
            "window_end_ms": hi,
            "request_count": len(bucket_recs),
            "processed_count": len(processed),
            "concurrency_peak": concurrency_peak,
            "concurrency_utilization_peak": round(concurrency_peak / workers, 3),
            "saturated": saturated,
            "queue_peak": queue_peak,
            "latency_total_ms": latency_stats,
            "service_ms": service_stats,
            "status_counts": dict(status_counts),
            "overload": bool(reasons),
            "overload_reasons": reasons,
        })

    overload_cells = [cell for cell in cells if cell["overload"]]
    ranking_pool = overload_cells if overload_cells else cells
    bottleneck_cell = max(
        ranking_pool,
        key=lambda cell: (cell["queue_peak"], cell["concurrency_peak"],
                          cell["latency_total_ms"]["p95_ms"] or 0),
    ) if ranking_pool else None

    instance_summary = []
    for instance in workers_by_instance:
        all_active = active_intervals.get(instance, [])
        all_queue = queue_intervals.get(instance, [])
        horizon_hi = max((end for _s, end in all_active), default=0)
        instance_summary.append({
            "instance": instance,
            "instance_label": labels.get(instance, instance),
            "workers": workers_by_instance[instance],
            "total_requests": sum(1 for recs in bucket_records.values()
                                  for rec in recs if rec["route"].get("target_instance") == instance),
            "concurrency_peak_overall": _peak_overlap(all_active, 0, max(horizon_hi, 1)),
            "queue_peak_overall": _peak_overlap(all_queue, 0, max(horizon_hi, 1)),
            "latency_total_ms": _latency_stats(instance_all_latency.get(instance, [])),
            "service_ms": _latency_stats(instance_all_service.get(instance, [])),
            "status_counts": dict(instance_status.get(instance, {})),
        })

    bottleneck = None
    if bottleneck_cell is not None:
        bottleneck = {
            "instance": bottleneck_cell["instance"],
            "instance_label": bottleneck_cell["instance_label"],
            "workers": bottleneck_cell["workers"],
            "window_start_ms": bottleneck_cell["window_start_ms"],
            "window_end_ms": bottleneck_cell["window_end_ms"],
            "window_index": bottleneck_cell["window_index"],
            "overload": bottleneck_cell["overload"],
            "rank_basis": {
                "queue_peak": bottleneck_cell["queue_peak"],
                "concurrency_peak": bottleneck_cell["concurrency_peak"],
                "concurrency_utilization_peak": bottleneck_cell["concurrency_utilization_peak"],
                "queue_warn": queue_warn,
                "p95_latency_ms": bottleneck_cell["latency_total_ms"]["p95_ms"],
                "latency_warn_ms": latency_warn_ms,
                "avg_latency_ms": bottleneck_cell["latency_total_ms"]["avg_ms"],
                "max_latency_ms": bottleneck_cell["latency_total_ms"]["max_ms"],
                "overload_reasons": bottleneck_cell["overload_reasons"],
            },
            "selection_rule": cap_cfg.get("selection_rule", ""),
            "verifiable_by": "capacity.cells 中同实例同时段记录的区间峰值扫描与分位数统计",
        }

    return {
        "schema": "plate-preview-capacity/v1",
        "window_ms": window_ms,
        "thresholds": {"queue_warn": queue_warn, "latency_warn_ms": latency_warn_ms},
        "peak_method": "半开区间 [start,end) 端点扫描求最大重叠；排队区间 [arrival,start)",
        "cells": cells,
        "overload_cells": [
            {"instance": c["instance"], "window_start_ms": c["window_start_ms"],
             "window_end_ms": c["window_end_ms"], "queue_peak": c["queue_peak"],
             "concurrency_peak": c["concurrency_peak"],
             "p95_latency_ms": c["latency_total_ms"]["p95_ms"]}
            for c in overload_cells
        ],
        "instance_summary": instance_summary,
        "bottleneck": bottleneck,
    }
