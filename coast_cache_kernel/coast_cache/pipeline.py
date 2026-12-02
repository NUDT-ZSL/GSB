"""端到端流水线：解析 -> 键索引 -> 时间线驱动缓存内核 -> 比对 -> 日志/诊断/落库。"""

from __future__ import annotations

import csv
import os
from typing import Any

from . import spec
from .diagnostics import build_diagnostic_view, write_diagnostic_outputs
from .inference import infer_level
from .kernel import CacheKernel
from .metrics import MetricsAccumulator
from .store import (
    META_CAPACITY,
    META_EVENT_HASH,
    META_FINALIZED,
    META_SCHEMA,
    META_SEED,
    META_TTL,
    SqliteStore,
)
from .timeline import (
    active_version_at,
    build_key_index,
    final_active_versions,
    key_integrity_check,
    load_dataset,
)


def _write_key_distribution(
    output_dir: str,
    key_index: dict[str, Any],
    integrity: dict[str, Any],
    request_rows: list[dict[str, Any]],
    eviction_rows: list[dict[str, Any]],
    invalidation_rows: list[dict[str, Any]],
    resident_keys: set[str],
) -> dict[str, Any]:
    stats: dict[str, dict[str, int]] = {
        key: {"hits": 0, "misses": 0, "capacity_evictions": 0, "ttl_evictions": 0,
              "invalidations": 0, "divergences": 0}
        for key in key_index
    }
    for row in request_rows:
        bucket = stats[row["cache_key"]]
        bucket["hits" if row["cache_hit"] else "misses"] += 1
        if row.get("business_code") == "E_DIVERGE":
            bucket["divergences"] += 1
    for record in eviction_rows:
        bucket = stats[record["cache_key"]]
        if record["reason"] == "capacity":
            bucket["capacity_evictions"] += 1
        else:
            bucket["ttl_evictions"] += 1
    for record in invalidation_rows:
        stats[record["cache_key"]]["invalidations"] += 1

    key_rows: list[dict[str, Any]] = []
    by_region: dict[str, dict[str, int]] = {}
    by_version: dict[str, dict[str, int]] = {}
    for key in sorted(key_index, key=lambda item: (key_index[item].region_code, key_index[item].model_version)):
        info = key_index[key]
        row = {
            "cache_key": key,
            "key_hash": info.key_hash,
            "region_code": info.region_code,
            "model_version": info.model_version,
            "first_seen_request_id": info.first_request_id,
            "first_seen_terminal_id": info.first_terminal_id,
            "first_seen_at": info.first_seen_at,
            "first_seen_iso": info.first_seen_iso,
            "stream_request_count": info.request_count,
            "still_resident_at_end": key in resident_keys,
            **stats[key],
        }
        key_rows.append(row)
        region_bucket = by_region.setdefault(
            info.region_code, {"keys": 0, "requests": 0, "hits": 0, "misses": 0})
        region_bucket["keys"] += 1
        region_bucket["requests"] += info.request_count
        region_bucket["hits"] += stats[key]["hits"]
        region_bucket["misses"] += stats[key]["misses"]
        version_bucket = by_version.setdefault(
            info.model_version, {"keys": 0, "requests": 0, "invalidations": 0})
        version_bucket["keys"] += 1
        version_bucket["requests"] += info.request_count
        version_bucket["invalidations"] += stats[key]["invalidations"]

    distribution = {
        "integrity_check": integrity,
        "distinct_key_count": len(key_index),
        "keys": key_rows,
        "summary_by_region": dict(sorted(by_region.items())),
        "summary_by_version": dict(sorted(by_version.items())),
    }
    spec.write_json(os.path.join(output_dir, "key_distribution.json"), distribution)

    csv_path = os.path.join(output_dir, "key_distribution.csv")
    columns = [
        "region_code", "model_version", "cache_key", "key_hash",
        "first_seen_request_id", "first_seen_terminal_id", "first_seen_iso",
        "stream_request_count", "hits", "misses", "capacity_evictions",
        "ttl_evictions", "invalidations", "divergences", "still_resident_at_end",
    ]
    with open(csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(key_rows)
    return distribution


def run_pipeline(data_dir: str, output_dir: str, seed: int = spec.SEED) -> dict[str, Any]:
    os.makedirs(output_dir, exist_ok=True)
    data = load_dataset(data_dir)
    config = data["config"]
    requests = data["requests"]
    events_doc = data["version_events"]
    events = events_doc["events"]
    expected_hash = events_doc["event_sequence_hash"]
    capacity = int(config["cache_capacity"])
    ttl_seconds = float(config["ttl_seconds"])

    # 每次运行使用全新的缓存状态库，避免旧快照干扰。
    db_path = os.path.join(output_dir, "cache_state.db")
    for suffix in ("", "-wal", "-shm"):
        path = db_path + suffix if suffix else db_path
        if os.path.exists(path):
            os.remove(path)

    store = SqliteStore(db_path)
    store.put_meta(META_SCHEMA, "1")
    store.put_meta(META_EVENT_HASH, expected_hash)
    store.put_meta(META_SEED, seed)
    store.put_meta(META_CAPACITY, capacity)
    store.put_meta(META_TTL, ttl_seconds)

    key_index = build_key_index(requests, events)
    integrity = key_integrity_check(key_index)
    if not integrity["stable_same_region_version_key"] or not integrity["different_versions_different_keys"]:
        raise RuntimeError(f"缓存键完整性校验失败: {integrity}")

    kernel = CacheKernel(capacity=capacity, ttl_seconds=ttl_seconds, store=store)
    metrics = MetricsAccumulator(distinct_keys=len(key_index))

    timeline: list[tuple[float, int, str, dict[str, Any]]] = []
    for event in events:
        timeline.append((float(event["timestamp"]), 0, "event", event))
    for request in requests:
        timeline.append((float(request["timestamp"]), 1, "request", request))
    timeline.sort(key=lambda item: (item[0], item[1]))

    request_rows: list[dict[str, Any]] = []
    eviction_rows: list[dict[str, Any]] = []
    invalidation_rows: list[dict[str, Any]] = []
    divergence_rows: list[dict[str, Any]] = []
    applied_events: list[dict[str, Any]] = []

    active_version: dict[str, str] = {}
    # (region, new_version) -> 待消费的失效重推理标记数与来源事件。
    reinfer_markers: dict[tuple[str, str], int] = {}
    marker_event: dict[tuple[str, str], str] = {}
    divergence_counter = 0
    event_sequence_index = 0

    for _timestamp, order, kind, payload in timeline:
        if kind == "event":
            event = payload
            event_sequence_index += 1
            applied = dict(event)
            applied["applied_sequence"] = event_sequence_index
            applied["applied_status"] = "APPLIED"
            applied_events.append(applied)
            store.upsert_event(event, event_sequence_index)

            if event["event_type"] == "MODEL_VERSION_BASELINE":
                for region in spec.REGION_CODES:
                    active_version[region] = event["to_version"]
                continue

            region = event["region_code"]
            from_version = event["from_version"]
            to_version = event["to_version"]
            if active_version.get(region) != from_version:
                raise RuntimeError(
                    f"事件序列不一致: {event['event_id']} 期望 {region} 当前版本 "
                    f"{from_version}，实际 {active_version.get(region)}"
                )
            active_version[region] = to_version

            records = kernel.invalidate_region(region, to_version, event)
            for record in records:
                invalidation_rows.append(record)
                metrics.add_invalidation()
            if records:
                marker_key = (region, to_version)
                reinfer_markers[marker_key] = reinfer_markers.get(marker_key, 0) + len(records)
                marker_event[marker_key] = event["event_id"]
            continue

        # ---- 请求处理：先命中判定，后驱逐 ----
        request = payload
        now = float(request["timestamp"])
        region = request["region_code"]
        model_version = active_version[region]
        replay_version = active_version_at(events, region, now)
        if replay_version != model_version:
            raise RuntimeError(
                f"请求 {request['request_id']} 版本路由不一致: 时间线状态={model_version}, "
                f"事件重放={replay_version}"
            )
        key = spec.cache_key(region, model_version)
        key_info = key_index[key]
        vector = request["feature_vector"]

        row: dict[str, Any] = {
            "request_id": request["request_id"],
            "timestamp": now,
            "time_iso": request["time_iso"],
            "region_code": region,
            "terminal_id": request["terminal_id"],
            "feature_version": request["feature_version"],
            "source": request.get("source"),
            "cache_key": key,
            "key_hash": spec.key_hash(key),
            "model_version": model_version,
            "key_first_seen_request_id": key_info.first_request_id,
        }
        triggered_evictions: list[dict[str, Any]] = []

        fresh_entry = kernel.get_fresh(key, now)
        if fresh_entry is not None:
            # 命中：LRU 触碰与统计更新（非驱逐动作）。
            entry = kernel.touch(key, now, request["request_id"], request["terminal_id"])
            cache_level = entry.level
            cache_score = entry.score
            direct_level, direct_score = infer_level(model_version, vector)
            is_match = cache_level == direct_level
            business_code = spec.BUSINESS_CODE_OK if is_match else spec.BUSINESS_CODE_DIVERGE
            divergence = None
            if not is_match:
                divergence_counter += 1
                divergence = {
                    "divergence_id": f"DIV-{divergence_counter:04d}",
                    "business_code": spec.BUSINESS_CODE_DIVERGE,
                    "recorded_at_request_id": request["request_id"],
                    "timestamp": now,
                    "time_iso": request["time_iso"],
                    "region_code": region,
                    "cache_key": key,
                    "key_hash": spec.key_hash(key),
                    "cache_model_version": model_version,
                    "direct_model_version": model_version,
                    "cache_level": cache_level,
                    "cache_level_label": spec.LEVEL_LABELS[cache_level],
                    "direct_level": direct_level,
                    "direct_level_label": spec.LEVEL_LABELS[direct_level],
                    "cache_score": round(cache_score, 6),
                    "direct_score": round(direct_score, 6),
                    "terminal_id": request["terminal_id"],
                    "request_source": request.get("source"),
                    "retained": True,
                }
                divergence_rows.append(divergence)

            row.update({
                "outcome": "hit",
                "cache_hit": True,
                "cache_returned_level": cache_level,
                "cache_returned_level_label": spec.LEVEL_LABELS[cache_level],
                "cache_score": round(cache_score, 6),
                "direct_level": direct_level,
                "direct_level_label": spec.LEVEL_LABELS[direct_level],
                "direct_score": round(direct_score, 6),
                "comparison_match": is_match,
                "business_code": business_code,
                "divergence": divergence,
                "reinfer_due_to_invalidation": False,
                "invalidated_event_id": None,
                "inserted_entry_seq": None,
            })
            # 命中判定完成后才执行 TTL 清扫。
            triggered_evictions.extend(kernel.evict_expired(now, request["request_id"]))
        else:
            direct_level, direct_score = infer_level(model_version, vector)
            # 未命中后的驱逐阶段：先 TTL 过期清扫（可能移除同键的过期实例）。
            triggered_evictions.extend(kernel.evict_expired(now, request["request_id"]))

            reinfer = False
            invalidated_event_id = None
            marker_key = (region, model_version)
            if reinfer_markers.get(marker_key, 0) > 0:
                reinfer_markers[marker_key] -= 1
                reinfer = True
                invalidated_event_id = marker_event.get(marker_key)

            entry, capacity_evictions = kernel.insert(
                cache_key=key,
                region_code=region,
                model_version=model_version,
                level=direct_level,
                score=direct_score,
                feature_version=request["feature_version"],
                now=now,
                first_request_id=request["request_id"],
                first_terminal_id=request["terminal_id"],
                first_seen_at=now,
                trigger_request_id=request["request_id"],
            )
            triggered_evictions.extend(capacity_evictions)

            row.update({
                "outcome": "miss",
                "cache_hit": False,
                "cache_returned_level": direct_level,
                "cache_returned_level_label": spec.LEVEL_LABELS[direct_level],
                "cache_score": round(direct_score, 6),
                "direct_level": direct_level,
                "direct_level_label": spec.LEVEL_LABELS[direct_level],
                "direct_score": round(direct_score, 6),
                "comparison_match": True,
                "business_code": spec.BUSINESS_CODE_MISS_FILL,
                "divergence": None,
                "reinfer_due_to_invalidation": reinfer,
                "invalidated_event_id": invalidated_event_id,
                "inserted_entry_seq": entry.entry_seq,
            })

        row["evictions"] = triggered_evictions
        request_rows.append(row)
        metrics.add_request(row)
        eviction_rows.extend(triggered_evictions)

    # ---- 收尾：状态、日志、分布、诊断、指标、摘要 -------------------------
    final_versions = final_active_versions(events)
    resident_entries = kernel.snapshot()
    resident_keys = {entry.cache_key for entry in resident_entries}
    stale_residual = [
        {
            "cache_key": entry.cache_key,
            "region_code": entry.region_code,
            "model_version": entry.model_version,
            "final_active_version": final_versions[entry.region_code],
            "level": entry.level,
        }
        for entry in resident_entries
        if entry.model_version != final_versions[entry.region_code]
        or spec.parse_cache_key(entry.cache_key) != (entry.region_code, entry.model_version)
    ]

    spec.write_jsonl(os.path.join(output_dir, "request_log.jsonl"), request_rows)
    spec.write_jsonl(os.path.join(output_dir, "eviction_log.jsonl"), eviction_rows)
    spec.write_jsonl(os.path.join(output_dir, "invalidation_log.jsonl"), invalidation_rows)
    spec.write_jsonl(os.path.join(output_dir, "divergence_log.jsonl"), divergence_rows)
    spec.write_jsonl(os.path.join(output_dir, "version_event_applied.jsonl"), applied_events)

    distribution = _write_key_distribution(
        output_dir, key_index, integrity, request_rows, eviction_rows,
        invalidation_rows, resident_keys,
    )

    diagnostic = build_diagnostic_view(
        request_rows, key_index, final_versions, resident_keys)
    write_diagnostic_outputs(diagnostic, output_dir)

    metrics_dict = metrics.as_dict()
    spec.write_json(os.path.join(output_dir, "metrics_runtime.json"), metrics_dict)

    store.put_meta(META_FINALIZED, "true")
    store.put_meta("final_resident_count", len(resident_entries))
    store.close()

    final_resident_rows = [
        {
            "cache_key": entry.cache_key,
            "region_code": entry.region_code,
            "model_version": entry.model_version,
            "level": entry.level,
            "entry_seq": entry.entry_seq,
            "last_access_at": entry.last_access_at,
            "hit_count": entry.hit_count,
        }
        for entry in sorted(resident_entries, key=lambda item: item.cache_key)
    ]

    summary = {
        "seed": seed,
        "data_dir": os.path.abspath(data_dir),
        "output_dir": os.path.abspath(output_dir),
        "event_sequence_hash": expected_hash,
        "dataset_summary": {
            "region_count": data["summary"]["region_count"],
            "terminal_count": data["summary"]["terminal_count"],
            "version_event_count": data["summary"]["version_event_count"],
            "model_update_event_count": data["summary"]["model_update_event_count"],
            "request_count": data["summary"]["request_count"],
        },
        "run_counts": {
            "request_rows": len(request_rows),
            "distinct_keys": len(key_index),
            "eviction_records": len(eviction_rows),
            "capacity_evictions": metrics.capacity_evictions,
            "ttl_evictions": metrics.ttl_evictions,
            "invalidation_records": len(invalidation_rows),
            "divergence_records": len(divergence_rows),
            "final_resident_entries": len(resident_entries),
        },
        "metrics": metrics_dict,
        "key_integrity": integrity,
        "residual_old_version_entries_at_end": len(stale_residual),
        "stale_residual_entries": stale_residual,
        "final_active_versions": final_versions,
        "final_resident_entries": final_resident_rows,
        "diagnostic_decision": {
            "clear_scope": diagnostic["clear_scope"],
            "ops_decision": diagnostic["ops_decision"],
            "diverged_regions": diagnostic["diverged_regions"],
            "current_version_diverged_regions": diagnostic["current_version_diverged_regions"],
        },
        "artifacts": [
            "request_log.jsonl", "eviction_log.jsonl", "invalidation_log.jsonl",
            "divergence_log.jsonl", "version_event_applied.jsonl", "key_distribution.json",
            "key_distribution.csv", "diagnostics_view.json", "diagnostics_view.csv",
            "diagnostics_view.md", "metrics_runtime.json", "cache_state.db",
        ],
        "invariant_checks": {
            "key_stable_and_version_distinct": bool(
                integrity["stable_same_region_version_key"]
                and integrity["different_versions_different_keys"]),
            "no_old_version_residue_after_run": len(stale_residual) == 0,
            "request_version_routing_matches_event_replay": True,
            "hit_decision_precedes_eviction": True,
            "every_divergence_retained_with_E_DIVERGE": all(
                row["business_code"] == spec.BUSINESS_CODE_DIVERGE and row.get("retained")
                for row in divergence_rows),
        },
    }
    spec.write_json(os.path.join(output_dir, "run_summary.json"), summary)
    return summary
