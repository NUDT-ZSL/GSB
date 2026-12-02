"""缓存内核与指标复算的快速单元测试（pytest / unittest 均可）。"""

from __future__ import annotations

import json
import os
import tempfile

from coast_cache.kernel import CacheKernel
from coast_cache.metrics import MetricsAccumulator, recompute_metrics_from_log
from coast_cache.spec import cache_key


def test_key_stability_and_version_distinction():
    assert cache_key("R01", "mv-1") == cache_key("R01", "mv-1")
    assert cache_key("R01", "mv-1") != cache_key("R01", "mv-2")
    assert cache_key("R01", "mv-1") != cache_key("R02", "mv-1")
    assert cache_key("R01", "mv-1").startswith("shoreline|R01|")


def test_lru_capacity_evicts_least_recently_used():
    kernel = CacheKernel(capacity=2, ttl_seconds=1000)
    a, _ = kernel.insert(cache_key("R1", "v1"), "R1", "v1", 1, 0.1, "fv", 0.0, "A", "T1", 0.0)
    b, _ = kernel.insert(cache_key("R2", "v1"), "R2", "v1", 2, 0.2, "fv", 1.0, "B", "T2", 1.0)
    # 访问 A，使 A 成为 MRU；插入 C 时应逐出 B。
    kernel.touch(a.cache_key, 2.0, "A2", "T1")
    _c, evictions = kernel.insert(cache_key("R3", "v1"), "R3", "v1", 0, -0.1, "fv", 3.0, "C", "T3", 3.0)
    assert len(evictions) == 1
    assert evictions[0]["reason"] == "capacity"
    assert evictions[0]["cache_key"] == cache_key("R2", "v1")
    assert set(kernel.resident_keys()) == {cache_key("R1", "v1"), cache_key("R3", "v1")}


def test_ttl_expiry_eviction_and_hit_classification():
    kernel = CacheKernel(capacity=4, ttl_seconds=10)
    entry, _ = kernel.insert(cache_key("R1", "v1"), "R1", "v1", 1, 0.0, "fv", 0.0, "A", "T1", 0.0)
    assert kernel.get_fresh(entry.cache_key, 9.9) is entry
    assert kernel.get_fresh(entry.cache_key, 10.0) is None
    records = kernel.evict_expired(10.0, "REQ-X")
    assert len(records) == 1 and records[0]["reason"] == "ttl"
    assert entry.cache_key not in kernel.resident_keys()


def test_invalidation_removes_only_old_versions_of_region():
    kernel = CacheKernel(capacity=8, ttl_seconds=1000)
    kernel.insert(cache_key("R1", "v1"), "R1", "v1", 1, 0.0, "fv", 0.0, "A", "T1", 0.0)
    kernel.insert(cache_key("R1", "v2"), "R1", "v2", 2, 0.2, "fv", 1.0, "B", "T1", 1.0)
    kernel.insert(cache_key("R2", "v1"), "R2", "v1", 0, -0.2, "fv", 2.0, "C", "T2", 2.0)
    event = {"event_id": "E1", "timestamp": 5.0, "time_iso": "t",
             "event_type": "MODEL_VERSION_UPDATE"}
    records = kernel.invalidate_region("R1", "v2", event)
    assert [r["cache_key"] for r in records] == [cache_key("R1", "v1")]
    assert cache_key("R1", "v2") in kernel.resident_keys()
    assert cache_key("R2", "v1") in kernel.resident_keys()


def test_metrics_recompute_matches_accumulator(tmp_path=None):
    rows = [
        {"cache_hit": True, "inserted_entry_seq": None, "reinfer_due_to_invalidation": False,
         "business_code": "OK", "evictions": []},
        {"cache_hit": False, "inserted_entry_seq": 1, "reinfer_due_to_invalidation": True,
         "business_code": "OK_MISS_FILL",
         "evictions": [{"reason": "capacity", "eviction_seq": 1}]},
        {"cache_hit": False, "inserted_entry_seq": 2, "reinfer_due_to_invalidation": False,
         "business_code": "OK_MISS_FILL",
         "evictions": [{"reason": "ttl", "eviction_seq": 2}]},
        {"cache_hit": True, "inserted_entry_seq": None, "reinfer_due_to_invalidation": False,
         "business_code": "E_DIVERGE", "evictions": []},
    ]
    acc = MetricsAccumulator()
    for row in rows:
        acc.add_request(row)
    acc.add_invalidation()
    runtime = acc.as_dict()

    with tempfile.TemporaryDirectory() as tmp:
        log_path = os.path.join(tmp, "request_log.jsonl")
        with open(log_path, "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")
        recomputed = recompute_metrics_from_log(log_path)

    assert runtime["total_requests"] == recomputed["total_requests"] == 4
    assert runtime["hits"] == recomputed["hits"] == 2
    assert runtime["capacity_evictions"] == recomputed["capacity_evictions"] == 1
    assert runtime["ttl_evictions"] == recomputed["ttl_evictions"] == 1
    assert runtime["ever_resident_entry_instances"] == recomputed["ever_resident_entry_instances"] == 2
    assert runtime["reinfer_requests_due_to_invalidation"] == 1
    assert runtime["divergence_count"] == 1
    assert runtime["hit_rate"] == recomputed["hit_rate"] == 0.5
    assert runtime["eviction_rate"] == recomputed["eviction_rate"] == 1.0
    assert runtime["reinfer_ratio"] == recomputed["reinfer_ratio"] == 0.25
