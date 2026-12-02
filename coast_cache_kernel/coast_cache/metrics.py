"""Metrics accumulator and independent log recomputation.

Definitions:
- hit_rate = hits / total_requests (per request).
- eviction_rate = (capacity LRU evictions + ttl expirations) / ever-resident
  entry instances; every miss inserts exactly one entry instance. Version
  invalidations are removed separately and remain in the resident denominator.
- reinfer_ratio = reinference requests caused by version invalidation / total.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

import numpy as np

from .spec import read_jsonl, write_json


@dataclass
class MetricsAccumulator:
    total_requests: int = 0
    hits: int = 0
    misses: int = 0
    insertions: int = 0
    capacity_evictions: int = 0
    ttl_evictions: int = 0
    version_invalidations: int = 0
    reinfer_requests: int = 0
    divergences: int = 0
    distinct_keys: int = 0

    def add_request(self, row: dict[str, Any]) -> None:
        self.total_requests += 1
        if row.get("cache_hit"):
            self.hits += 1
        else:
            self.misses += 1
        if row.get("inserted_entry_seq") is not None:
            self.insertions += 1
        if row.get("reinfer_due_to_invalidation"):
            self.reinfer_requests += 1
        if row.get("business_code") == "E_DIVERGE":
            self.divergences += 1
        for eviction in row.get("evictions", []):
            if eviction.get("reason") == "capacity":
                self.capacity_evictions += 1
            elif eviction.get("reason") == "ttl":
                self.ttl_evictions += 1

    def add_invalidation(self) -> None:
        self.version_invalidations += 1

    def rates(self) -> dict[str, float]:
        hit_rate = self.hits / self.total_requests if self.total_requests else 0.0
        evicted = self.capacity_evictions + self.ttl_evictions
        eviction_rate = evicted / self.insertions if self.insertions else 0.0
        reinfer_ratio = (
            self.reinfer_requests / self.total_requests if self.total_requests else 0.0
        )
        return {
            "hit_rate": round(hit_rate, 12),
            "eviction_rate": round(eviction_rate, 12),
            "reinfer_ratio": round(reinfer_ratio, 12),
        }

    def as_dict(self) -> dict[str, Any]:
        evicted = self.capacity_evictions + self.ttl_evictions
        rates = self.rates()
        return {
            "metric_definitions": {
                "hit_rate": "hits / total_requests",
                "eviction_rate": "(capacity_evictions + ttl_evictions) / ever_resident_entry_instances",
                "reinfer_ratio": "reinfer_requests_due_to_invalidation / total_requests",
                "ever_resident_entry_instances": "count of inserted entry instances (one per miss)",
            },
            "total_requests": self.total_requests,
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": rates["hit_rate"],
            "ever_resident_entry_instances": self.insertions,
            "distinct_cache_keys": self.distinct_keys,
            "capacity_evictions": self.capacity_evictions,
            "ttl_evictions": self.ttl_evictions,
            "evicted_entries_total": evicted,
            "eviction_rate": rates["eviction_rate"],
            "version_invalidated_entries": self.version_invalidations,
            "removals_total": evicted + self.version_invalidations,
            "reinfer_requests_due_to_invalidation": self.reinfer_requests,
            "reinfer_ratio": rates["reinfer_ratio"],
            "divergence_count": self.divergences,
        }


def recompute_metrics_from_log(request_log_path: str) -> dict[str, Any]:
    """Recompute the three metrics from the per-request log (NumPy cross-check)."""
    rows = read_jsonl(request_log_path)
    total = len(rows)

    hit_array = np.array([bool(row.get("cache_hit")) for row in rows], dtype=np.int64)
    insert_array = np.array(
        [row.get("inserted_entry_seq") is not None for row in rows], dtype=np.int64
    )
    reinfer_array = np.array(
        [bool(row.get("reinfer_due_to_invalidation")) for row in rows], dtype=np.int64
    )
    diverge_array = np.array(
        [row.get("business_code") == "E_DIVERGE" for row in rows], dtype=np.int64
    )

    capacity_count = 0
    ttl_count = 0
    for row in rows:
        for eviction in row.get("evictions", []):
            if eviction.get("reason") == "capacity":
                capacity_count += 1
            elif eviction.get("reason") == "ttl":
                ttl_count += 1

    hits = int(hit_array.sum())
    insertions = int(insert_array.sum())
    reinfer = int(reinfer_array.sum())
    divergences = int(diverge_array.sum())
    evicted = capacity_count + ttl_count

    hit_rate = hits / total if total else 0.0
    eviction_rate = evicted / insertions if insertions else 0.0
    reinfer_ratio = reinfer / total if total else 0.0
    numpy_crosscheck = {
        "hit_rate_np_mean": round(float(hit_array.mean()) if total else 0.0, 12),
        "reinfer_ratio_np_mean": round(
            float(reinfer_array.mean()) if total else 0.0, 12
        ),
        "eviction_rate_np": round(
            float(np.float64(evicted) / np.float64(insertions)) if insertions else 0.0, 12
        ),
        "numpy_version": np.__version__,
    }

    return {
        "source_log": request_log_path,
        "total_requests": total,
        "hits": hits,
        "misses": total - hits,
        "hit_rate": round(hit_rate, 12),
        "ever_resident_entry_instances": insertions,
        "capacity_evictions": capacity_count,
        "ttl_evictions": ttl_count,
        "evicted_entries_total": evicted,
        "eviction_rate": round(eviction_rate, 12),
        "reinfer_requests_due_to_invalidation": reinfer,
        "reinfer_ratio": round(reinfer_ratio, 12),
        "divergence_count": divergences,
        "numpy_crosscheck": numpy_crosscheck,
    }


def compare_metrics(runtime: dict[str, Any], recomputed: dict[str, Any]) -> dict[str, Any]:
    """Item-by-item comparison of runtime accumulators vs log recomputation."""
    count_keys = [
        "total_requests",
        "hits",
        "misses",
        "ever_resident_entry_instances",
        "capacity_evictions",
        "ttl_evictions",
        "evicted_entries_total",
        "reinfer_requests_due_to_invalidation",
        "divergence_count",
    ]
    rate_keys = ["hit_rate", "eviction_rate", "reinfer_ratio"]
    items: list[dict[str, Any]] = []
    all_equal = True
    for key in count_keys + rate_keys:
        runtime_value = runtime.get(key)
        recomputed_value = recomputed.get(key)
        if key in rate_keys:
            equal = abs(float(runtime_value) - float(recomputed_value)) <= 1e-12
            delta: Any = abs(float(runtime_value) - float(recomputed_value))
        else:
            equal = runtime_value == recomputed_value
            delta = 0 if equal else "mismatch"
        all_equal = all_equal and equal
        items.append(
            {
                "metric": key,
                "runtime": runtime_value,
                "recomputed_from_request_log": recomputed_value,
                "equal": bool(equal),
                "abs_delta": delta,
            }
        )
    cross = recomputed.get("numpy_crosscheck", {})
    numpy_rates_ok = (
        abs(cross.get("hit_rate_np_mean", 0) - runtime["hit_rate"]) <= 1e-12
        and abs(cross.get("reinfer_ratio_np_mean", 0) - runtime["reinfer_ratio"]) <= 1e-12
        and abs(cross.get("eviction_rate_np", 0) - runtime["eviction_rate"]) <= 1e-12
    )
    return {
        "all_metrics_equal": bool(all_equal and numpy_rates_ok),
        "numpy_crosscheck_rates_equal": bool(numpy_rates_ok),
        "items": items,
    }


def run_recompute_check(output_dir: str) -> dict[str, Any]:
    request_log = os.path.join(output_dir, "request_log.jsonl")
    runtime_path = os.path.join(output_dir, "metrics_runtime.json")
    recomputed = recompute_metrics_from_log(request_log)
    write_json(os.path.join(output_dir, "metrics_recomputed.json"), recomputed)
    with open(runtime_path, "r", encoding="utf-8") as handle:
        runtime = json.load(handle)
    check = compare_metrics(runtime, recomputed)
    write_json(os.path.join(output_dir, "metrics_check.json"), check)
    return check
