from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .dataset import Dataset, manifest_shards, metadata_shards
from .link import LinkTable


@dataclass(frozen=True)
class ShardView:
    shard_id: str
    stele_id: str
    category: str
    shard_index: int
    version: int
    length_bytes: int
    digest: str | None
    cacheable: bool
    cache_key: str
    payload_file: str | None = None


def build_shard_views(dataset: Dataset) -> dict[str, ShardView]:
    manifests = {str(row["shard_id"]): row for row in manifest_shards(dataset)}
    metadata = {str(row["shard_id"]): row for row in metadata_shards(dataset)}
    views: dict[str, ShardView] = {}
    for shard_id, manifest_row in manifests.items():
        meta = metadata.get(shard_id, {})
        stele_id = str(manifest_row.get("stele_id", meta.get("stele_id", "UNKNOWN_STELE")))
        version = int(meta.get("version", manifest_row.get("version", 1)))
        cacheable = bool(meta.get("cacheable", manifest_row.get("cacheable", True)))
        category = str(meta.get("category", manifest_row.get("category", "unknown")))
        cache_key = f"stele:{stele_id}:shard:{shard_id}:v{version}"
        views[shard_id] = ShardView(
            shard_id=shard_id,
            stele_id=stele_id,
            category=category,
            shard_index=int(manifest_row.get("shard_index", 0)),
            version=version,
            length_bytes=int(manifest_row["length_bytes"]),
            digest=str(manifest_row.get("digest")) if manifest_row.get("digest") is not None else None,
            cacheable=cacheable,
            cache_key=cache_key,
            payload_file=str(manifest_row["payload_file"]) if manifest_row.get("payload_file") else None,
        )
    return views


class WindowLedger:
    """Sliding access window with explicit logical-time boundary semantics."""

    def __init__(self, window_ms: int, boundary: str = "exclude_start"):
        self.window_ms = int(window_ms)
        self.boundary = boundary
        self.events: list[dict[str, Any]] = []

    def add(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    def prune(self, logical_time_ms: int) -> list[dict[str, Any]]:
        window_start = int(logical_time_ms) - self.window_ms
        if self.boundary == "include_start":
            kept = [
                event
                for event in self.events
                if int(event["logical_time_ms"]) >= window_start
                and int(event["logical_time_ms"]) <= int(logical_time_ms)
            ]
            removed = [
                event
                for event in self.events
                if not (
                    int(event["logical_time_ms"]) >= window_start
                    and int(event["logical_time_ms"]) <= int(logical_time_ms)
                )
            ]
        else:
            kept = [
                event
                for event in self.events
                if int(event["logical_time_ms"]) > window_start
                and int(event["logical_time_ms"]) <= int(logical_time_ms)
            ]
            removed = [
                event
                for event in self.events
                if not (
                    int(event["logical_time_ms"]) > window_start
                    and int(event["logical_time_ms"]) <= int(logical_time_ms)
                )
            ]
        self.events = kept
        return removed

    def aggregate(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        miss_counts: dict[str, int] = {}
        cost_sum: dict[str, float] = {}
        cost_events: dict[str, int] = {}
        last_seq: dict[str, int] = {}
        for event in self.events:
            shard_id = str(event["shard_id"])
            counts[shard_id] = counts.get(shard_id, 0) + 1
            if bool(event.get("is_miss")):
                miss_counts[shard_id] = miss_counts.get(shard_id, 0) + 1
            cost = float(event.get("estimated_cost_ms", 0.0))
            cost_sum[shard_id] = cost_sum.get(shard_id, 0.0) + cost
            cost_events[shard_id] = cost_events.get(shard_id, 0) + 1
            last_seq[shard_id] = max(last_seq.get(shard_id, -1), int(event["seq"]))
        cost_average = {
            shard_id: cost_sum[shard_id] / cost_events[shard_id]
            for shard_id in cost_sum
            if cost_events.get(shard_id)
        }
        return {
            "window_ms": self.window_ms,
            "boundary": self.boundary,
            "active_event_count": len(self.events),
            "counts": counts,
            "miss_counts": miss_counts,
            "cost_sum_ms": {key: round(value, 6) for key, value in cost_sum.items()},
            "cost_average_ms": {key: round(value, 6) for key, value in cost_average.items()},
            "last_seq_by_shard": last_seq,
        }


def tier_for_score(score: float, tiers: list[dict[str, Any]]) -> dict[str, Any]:
    for tier in tiers:
        if score >= float(tier["min_score"]):
            return tier
    return tiers[-1]


def score_shards(
    views: dict[str, ShardView],
    stats: dict[str, Any],
    link_table: LinkTable,
    logical_time_ms: int,
    config: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    scoring_config = config["scoring"]
    heat_weight = float(scoring_config["heat_weight"])
    cost_weight = float(scoring_config["cost_weight"])
    heat_saturation = float(scoring_config["heat_saturation_requests"])
    cost_saturation = float(scoring_config["cost_saturation_latency_ms"])
    tiers = scoring_config["tiers"]
    link = link_table.asof(logical_time_ms)
    scores: dict[str, dict[str, Any]] = {}

    for shard_id, view in views.items():
        access_count = int(stats["counts"].get(shard_id, 0))
        miss_count = int(stats["miss_counts"].get(shard_id, 0))
        cost_ms = float(
            link_table.estimated_latency_ms(view.length_bytes, logical_time_ms)
        )
        heat_norm = min(access_count / heat_saturation, 1.0) if heat_saturation > 0 else 0.0
        cost_norm = min(cost_ms / cost_saturation, 1.0) if cost_saturation > 0 else 0.0
        raw_score = heat_weight * heat_norm + cost_weight * cost_norm

        if view.cacheable:
            tier = tier_for_score(raw_score, tiers)
            effective_score = raw_score
            tier_name = str(tier["name"])
            tier_rank = int(tier["tier_rank"])
            residency_eligible = True
            score_basis = (
                f"窗口 {config['window_ms']}ms（边界 {config['window_boundary']}）内访问 {access_count} 次，"
                f"热度归一化 {heat_norm:.3f}；按 {link['bandwidth_bps'] / 1_000_000:.2f}Mbps、"
                f"RTT {link['rtt_ms']:.1f}ms 和 {view.length_bytes} 字节换算预计回源 {cost_ms:.3f}ms，"
                f"代价归一化 {cost_norm:.3f}；加权分 {effective_score:.6f}，进入 {tier_name}。"
            )
        else:
            tier_name = "P0_NON_RESIDENT"
            tier_rank = 0
            effective_score = 0.0
            residency_eligible = False
            score_basis = (
                f"分片元数据声明 cacheable=false；尽管窗口访问 {access_count} 次、"
                f"预计回源 {cost_ms:.3f}ms，仍强制降为 P0_NON_RESIDENT，不进入驻留集合。"
            )

        scores[shard_id] = {
            "shard_id": shard_id,
            "stele_id": view.stele_id,
            "category": view.category,
            "cache_key": view.cache_key,
            "version": view.version,
            "length_bytes": view.length_bytes,
            "cacheable": view.cacheable,
            "window_access_count": access_count,
            "window_miss_count": miss_count,
            "window_cost_sum_ms": stats["cost_sum_ms"].get(shard_id, 0.0),
            "window_cost_average_ms": stats["cost_average_ms"].get(shard_id, 0.0),
            "latest_link_sample_id": link["sample_id"],
            "link_logical_time_ms": link["logical_time_ms"],
            "bandwidth_bps": link["bandwidth_bps"],
            "rtt_ms": link["rtt_ms"],
            "source_cost_score_ms": round(cost_ms, 6),
            "heat_norm": round(heat_norm, 9),
            "cost_norm": round(cost_norm, 9),
            "raw_priority_score": round(raw_score, 9),
            "priority_score": round(effective_score, 9),
            "priority_tier": tier_name,
            "tier_rank": tier_rank,
            "residency_eligible": residency_eligible,
            "basis": score_basis,
        }
    return scores


def rank_score_rows(scores: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        scores.values(),
        key=lambda row: (
            -int(row["tier_rank"]),
            -float(row["priority_score"]),
            -int(row["window_access_count"]),
            -float(row["source_cost_score_ms"]),
            str(row["shard_id"]),
        ),
    )
