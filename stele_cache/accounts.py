from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .config import threshold_for_category


def _frequent_source_shards(
    decisions: list[dict[str, Any]],
    category: str | None = None,
    stele_id: str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    counts: Counter[str] = Counter()
    bytes_total: dict[str, int] = defaultdict(int)
    latency_total: dict[str, float] = defaultdict(float)
    metadata: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        if decision["decision"] != "miss":
            continue
        if category is not None and decision.get("category") != category:
            continue
        if stele_id is not None and decision.get("stele_id") != stele_id:
            continue
        shard_id = str(decision["shard_id"])
        counts[shard_id] += 1
        bytes_total[shard_id] += int(decision.get("source_bytes", 0))
        latency_total[shard_id] += float(decision.get("source_latency_ms") or 0.0)
        metadata[shard_id] = {
            "stele_id": decision.get("stele_id"),
            "category": decision.get("category"),
            "cache_key": decision.get("cache_key"),
            "length_bytes": decision.get("source_bytes", 0),
        }
    ranked = sorted(
        counts.items(),
        key=lambda item: (
            -item[1],
            -round(latency_total[item[0]], 6),
            item[0],
        ),
    )[:limit]
    return [
        {
            "shard_id": shard_id,
            "source_count": count,
            "source_bytes": bytes_total[shard_id],
            "total_source_latency_ms": round(latency_total[shard_id], 6),
            **metadata[shard_id],
        }
        for shard_id, count in ranked
    ]


def _group_report(
    key: tuple[str, str | None],
    decisions: list[dict[str, Any]],
    config: dict[str, Any],
    include_shard_details: bool,
) -> dict[str, Any]:
    stele_id, category = key
    group_decisions = [
        decision
        for decision in decisions
        if (stele_id is None or decision.get("stele_id") == stele_id)
        and (category is None or decision.get("category") == category)
    ]
    requests = len(group_decisions)
    hits = sum(1 for decision in group_decisions if decision["hit"])
    misses = requests - hits
    hit_rate = hits / requests if requests else 0.0
    threshold = threshold_for_category(config, category)
    latency_values = [
        float(decision["source_latency_ms"])
        for decision in group_decisions
        if decision.get("source_latency_ms") is not None
    ]
    report: dict[str, Any] = {
        "stele_id": stele_id,
        "category": category,
        "request_count": requests,
        "hit_count": hits,
        "miss_count": misses,
        "hit_rate": round(hit_rate, 9),
        "threshold": threshold,
        "below_threshold": bool(requests > 0 and hit_rate < threshold),
        "total_source_bytes": sum(int(decision.get("source_bytes", 0)) for decision in group_decisions),
        "total_source_latency_ms": round(sum(latency_values), 6),
        "average_source_latency_ms": round(sum(latency_values) / len(latency_values), 6) if latency_values else 0.0,
        "max_source_latency_ms": round(max(latency_values), 6) if latency_values else 0.0,
    }
    if include_shard_details:
        report["high_frequency_source_shards"] = _frequent_source_shards(
            decisions,
            category=category,
            stele_id=stele_id,
            limit=int(config["accounting"]["top_source_shards"]),
        )
    return report


def build_accounts(decisions: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    total_requests = len(decisions)
    hit_count = sum(1 for decision in decisions if decision["hit"])
    miss_count = total_requests - hit_count
    latency_values = [
        float(decision["source_latency_ms"])
        for decision in decisions
        if decision.get("source_latency_ms") is not None
    ]
    prefetch_latency = sum(
        float(decision.get("prefetch", {}).get("prefetch_source_latency_ms", 0.0))
        for decision in decisions
    )
    prefetch_bytes = sum(
        int(decision.get("prefetch", {}).get("prefetch_source_bytes", 0))
        for decision in decisions
    )
    prefetch_selected = sum(len(decision.get("prefetch_shards", [])) for decision in decisions)
    prefetch_admitted = sum(
        len(decision.get("prefetch", {}).get("admitted_shard_ids", [])) for decision in decisions
    )

    stele_category_keys = sorted(
        {(decision.get("stele_id"), decision.get("category")) for decision in decisions},
        key=lambda key: (str(key[0]), str(key[1])),
    )
    by_stele_category = [
        _group_report(key, decisions, config, include_shard_details=True)
        for key in stele_category_keys
    ]

    category_keys = sorted({(None, decision.get("category")) for decision in decisions}, key=lambda key: str(key[1]))
    by_category = [_group_report(key, decisions, config, include_shard_details=False) for key in category_keys]
    for report in by_category:
        if report["below_threshold"]:
            report["high_frequency_source_shards"] = _frequent_source_shards(
                decisions,
                category=report["category"],
                limit=int(config["accounting"]["top_source_shards"]),
            )

    by_stele_keys = sorted({(decision.get("stele_id"), None) for decision in decisions}, key=lambda key: str(key[0]))
    by_stele = [_group_report(key, decisions, config, include_shard_details=False) for key in by_stele_keys]

    low_groups = [report for report in by_stele_category if report["below_threshold"]]
    low_categories = [report for report in by_category if report["below_threshold"]]

    return {
        "schema_version": 1,
        "summary": {
            "total_requests": total_requests,
            "hit_count": hit_count,
            "miss_count": miss_count,
            "hit_rate": round(hit_count / total_requests, 9) if total_requests else 0.0,
            "miss_rate": round(miss_count / total_requests, 9) if total_requests else 0.0,
            "demand_source_bytes": sum(int(decision.get("source_bytes", 0)) for decision in decisions),
            "total_source_latency_ms": round(sum(latency_values), 6),
            "average_source_latency_ms": round(sum(latency_values) / len(latency_values), 6) if latency_values else 0.0,
            "p95_source_latency_ms": round(_percentile(latency_values, 95), 6) if latency_values else 0.0,
            "max_source_latency_ms": round(max(latency_values), 6) if latency_values else 0.0,
            "prefetch_selected_shard_count": prefetch_selected,
            "prefetch_admitted_shard_count": prefetch_admitted,
            "prefetch_source_bytes": prefetch_bytes,
            "prefetch_source_latency_ms": round(prefetch_latency, 6),
            "eviction_count": sum(len(decision.get("eviction_ids", [])) for decision in decisions),
        },
        "by_stele_category": by_stele_category,
        "by_category": by_category,
        "by_stele": by_stele,
        "low_hit_rate_stele_category_groups": low_groups,
        "low_hit_rate_categories": low_categories,
        "high_frequency_source_shards_overall": _frequent_source_shards(
            decisions, limit=int(config["accounting"]["top_source_shards"])
        ),
    }


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile / 100.0
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


def build_request_account_rows(decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    cumulative_hits = 0
    cumulative_latency = 0.0
    for decision in decisions:
        cumulative_hits += int(decision["hit"])
        cumulative_latency += float(decision.get("source_latency_ms") or 0.0)
        cumulative_requests = decision["seq"] + 1 if isinstance(decision.get("seq"), int) else len(rows) + 1
        rows.append(
            {
                "seq": decision["seq"],
                "request_id": decision.get("request_id"),
                "logical_time_ms": decision["logical_time_ms"],
                "stele_id": decision["stele_id"],
                "category": decision["category"],
                "shard_id": decision["shard_id"],
                "cache_key": decision["cache_key"],
                "decision": decision["decision"],
                "hit": decision["hit"],
                "hit_version": decision.get("hit_version"),
                "hit_cache_key": decision.get("hit_cache_key"),
                "hit_origin": decision.get("hit_origin"),
                "source_initiated_at_ms": decision.get("source_fetch", {}).get("initiated_at_ms") if decision.get("source_fetch") else None,
                "source_shard_ids": decision.get("source_fetch", {}).get("demand_shard_ids", []) if decision.get("source_fetch") else [],
                "source_latency_ms": decision.get("source_latency_ms"),
                "source_bytes": decision.get("source_bytes", 0),
                "link_sample_id": decision.get("source_fetch", {}).get("link_sample", {}).get("sample_id") if decision.get("source_fetch") else None,
                "prefetch_shards": decision.get("prefetch_shards", []),
                "prefetch_source_latency_ms": decision.get("prefetch", {}).get("prefetch_source_latency_ms", 0.0),
                "evicted_shard_ids": decision.get("evicted_shard_ids", []),
                "cache_used_bytes_after": decision.get("cache_budget_after", {}).get("resident_bytes"),
                "cumulative_requests": cumulative_requests,
                "cumulative_hits": cumulative_hits,
                "cumulative_hit_rate": round(cumulative_hits / cumulative_requests, 9),
                "cumulative_source_latency_ms": round(cumulative_latency, 6),
            }
        )
    return rows
