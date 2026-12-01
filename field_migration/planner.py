"""Capacity-aware rebalance planning and deterministic batch scheduling."""

from __future__ import annotations

from typing import Any

from .bandwidth import available_bandwidth, resolve_samples
from .model import (
    digest,
    node_by_id,
    offset_time,
)
from .priority import effective_terminals, priority_records
from .validation import validate_scenario


PRIORITY_POLICY = {
    "size": "2.0 分/MiB，最高 40 分",
    "duration": "0.5 分/分钟，最高 30 分",
    "terminal_failed": "+50 分",
    "terminal_new": "+25 分",
    "levels": {"critical": ">=70", "high": ">=45", "medium": ">=20", "low": "<20"},
    "tie_break": "总分降序后按 chunk_id 字典序升序",
}


def _ratio(used: int, capacity: int) -> float:
    return float(used) / float(capacity) if capacity else float("inf")


def _choose_target(
    chunk: dict[str, Any],
    source_id: str,
    projected: dict[str, int],
    current_used: dict[str, int],
    inbound_reserved: dict[str, int],
    nodes: dict[str, dict[str, Any]],
) -> tuple[str | None, str]:
    source_before = _ratio(projected[source_id], nodes[source_id]["capacity_bytes"])
    size = int(chunk["size_bytes"])
    choices: list[tuple[float, float, str]] = []
    any_capacity = False
    any_accepting = False
    for node_id, node in nodes.items():
        if node_id == source_id:
            continue
        if not node.get("accepting_migrations", True):
            continue
        any_accepting = True
        if (
            current_used[node_id] + inbound_reserved[node_id] + size
            > int(node["capacity_bytes"])
        ):
            continue
        any_capacity = True
        target_after = _ratio(
            projected[node_id] + size, int(node["capacity_bytes"])
        )
        if target_after > source_before + 1e-12:
            continue
        choices.append((target_after, _ratio(projected[node_id], node["capacity_bytes"]), node_id))
    if choices:
        choices.sort(key=lambda item: (item[0], item[1], item[2]))
        return choices[0][2], "capacity_and_balance_constraints_met"
    if not any_accepting:
        return None, "NO_ACCEPTING_TARGET"
    if not any_capacity:
        return None, "TARGET_CAPACITY_EXHAUSTED"
    return None, "NO_BALANCING_TARGET"


def _select_candidates(
    scenario: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    nodes = node_by_id(scenario)
    chunks = {chunk["id"]: chunk for chunk in scenario["chunks"]}
    used = {node_id: 0 for node_id in nodes}
    for chunk in scenario["chunks"]:
        used[chunk["node_id"]] += int(chunk["size_bytes"])
    projected = dict(used)
    inbound_reserved = {node_id: 0 for node_id in nodes}
    total_used = sum(used.values())
    total_capacity = sum(int(node["capacity_bytes"]) for node in nodes.values())
    goal_ratio = _ratio(total_used, total_capacity)
    terminals = effective_terminals(scenario)
    ranked = priority_records(scenario, terminals)
    selected: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    priority_order: list[dict[str, Any]] = []

    for rank, record in enumerate(ranked, start=1):
        chunk = chunks[record["chunk_id"]]
        source_id = chunk["node_id"]
        source_ratio = _ratio(projected[source_id], nodes[source_id]["capacity_bytes"])
        enriched = dict(record)
        enriched["priority_rank"] = rank
        enriched["source_node_id"] = source_id
        if source_ratio <= goal_ratio + 1e-12:
            enriched["candidate_status"] = "not_candidate"
            enriched["reason_code"] = "SOURCE_AT_OR_BELOW_BALANCE_GOAL"
            enriched["reason"] = (
                "源节点投影利用率不高于全站目标利用率，无需迁出该分片"
            )
            priority_order.append(enriched)
            continue
        target_id, reason_code = _choose_target(
            chunk, source_id, projected, used, inbound_reserved, nodes
        )
        if target_id is None:
            enriched["candidate_status"] = "deferred"
            enriched["target_node_id"] = None
            enriched["reason_code"] = reason_code
            if reason_code == "TARGET_CAPACITY_EXHAUSTED":
                reason = "所有可接收节点按目标容量核验后均放不下该分片，暂缓迁移"
            elif reason_code == "NO_BALANCING_TARGET":
                reason = "没有既能容纳该分片又能降低失衡程度的目标节点，暂缓迁移"
            else:
                reason = "没有可接收迁移的节点，暂缓迁移"
            enriched["reason"] = reason
            deferred.append(enriched)
            priority_order.append(enriched)
            continue

        projected[source_id] -= int(chunk["size_bytes"])
        projected[target_id] += int(chunk["size_bytes"])
        inbound_reserved[target_id] += int(chunk["size_bytes"])
        enriched["candidate_status"] = "selected"
        enriched["target_node_id"] = target_id
        enriched["reason_code"] = reason_code
        enriched["reason"] = "目标节点容量充足，迁移后源/目标利用率更均衡"
        selected.append(enriched)
        priority_order.append(enriched)

    return selected, deferred, priority_order


def _sample_at(
    samples: list[int], cursor: int
) -> tuple[int, bool, bool]:
    """Return sample, reused flag, and exhaustion flag."""

    if cursor < len(samples):
        return samples[cursor], False, False
    if not samples:
        return 0, False, True
    return samples[-1], True, True


def _build_source_batches(
    scenario: dict[str, Any],
    source_id: str,
    candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    profile = resolve_samples(scenario, source_id)
    limit = int(profile["uplink_limit_bps"])
    samples = list(profile["upload_usage_samples_bps"])
    batch_seconds = float(profile["batch_seconds"])
    reserve = float(profile["migration_reserve_ratio"])
    cursor = 0
    batches: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    unscheduled: list[dict[str, Any]] = []
    pending = list(candidates)
    sample_reuse_count = 0
    limit_checks = [
        available_bandwidth(limit, sample, reserve) for sample in samples
    ]
    if not any(item["migration_limit_bps"] > 0 for item in limit_checks):
        for sample_index, (sample, bandwidth) in enumerate(
            zip(samples, limit_checks)
        ):
            decisions.append(
                {
                    "source_node_id": source_id,
                    "sample_index": sample_index,
                    "uplink_limit_bps": limit,
                    "upload_usage_bps": sample,
                    **bandwidth,
                    "sample_reused": False,
                    "sample_series_exhausted": sample_index == len(samples) - 1,
                }
            )
        for candidate in pending:
            candidate["candidate_status"] = "deferred"
            candidate["reason_code"] = "ZERO_AVAILABLE_BANDWIDTH"
            candidate["reason"] = (
                "所有带宽采样的上传占用均已达到或超过上行上限，"
                "可用迁移带宽为 0，暂缓迁移"
            )
            unscheduled.append(candidate)
        return batches, decisions, unscheduled

    while pending:
        sample, reused, exhausted = _sample_at(samples, cursor)
        if exhausted and reused:
            sample_reuse_count += 1
            if sample_reuse_count > 1:
                for candidate in pending:
                    candidate["candidate_status"] = "deferred"
                    if limit_checks[-1]["migration_limit_bps"] == 0:
                        candidate["reason_code"] = "ZERO_AVAILABLE_BANDWIDTH"
                        candidate["reason"] = (
                            "最后一个带宽采样已无可用迁移带宽，暂缓迁移"
                        )
                    else:
                        candidate["reason_code"] = "BANDWIDTH_SERIES_EXHAUSTED"
                        candidate["reason"] = (
                            "带宽采样序列已耗尽，后续分片未获限速配额"
                        )
                    unscheduled.append(candidate)
                break
        cursor += 1
        bandwidth = available_bandwidth(limit, sample, reserve)
        decision = {
            "source_node_id": source_id,
            "sample_index": cursor - 1,
            "uplink_limit_bps": limit,
            "upload_usage_bps": sample,
            **bandwidth,
            "sample_reused": reused,
            "sample_series_exhausted": exhausted,
        }
        decisions.append(decision)
        if bandwidth["migration_limit_bps"] == 0:
            continue

        rate = int(bandwidth["migration_limit_bps"])
        target_id = pending[0]["target_node_id"]
        chunk_ids: list[str] = []
        planned_bytes = 0
        while pending and pending[0]["target_node_id"] == target_id:
            candidate = pending[0]
            size = int(candidate["size_bytes"])
            projected_seconds = (
                (planned_bytes + size) * 8.0 / float(rate)
                if rate
                else 0.0
            )
            if chunk_ids and projected_seconds > batch_seconds:
                break
            chunk_ids.append(candidate["chunk_id"])
            planned_bytes += size
            pending.pop(0)
            if planned_bytes * 8.0 / float(rate) > batch_seconds:
                break
        duration = planned_bytes * 8.0 / float(rate)
        batches.append(
            {
                "source_node_id": source_id,
                "target_node_id": target_id,
                "chunk_ids": chunk_ids,
                "planned_bytes": planned_bytes,
                "uplink_limit_bps": limit,
                "upload_usage_bps": sample,
                "available_bps": bandwidth["available_bps"],
                "migration_limit_bps": rate,
                "combined_occupied_bps": bandwidth["combined_occupied_bps"],
                "headroom_bps": bandwidth["headroom_bps"],
                "batch_seconds": batch_seconds,
                "estimated_duration_seconds": round(duration, 3),
                "bandwidth_conclusion": bandwidth["conclusion"],
                "sample_index": cursor - 1,
                "sample_reused": reused,
                "bandwidth_sample_reused": reused,
                "priority_rank": int(pending[0]["priority_rank"] - 1)
                if pending
                else int(candidates[-1]["priority_rank"]),
            }
        )
    return batches, decisions, unscheduled


def _batch_priority_rank(batch: dict[str, Any], order: dict[str, int]) -> int:
    return min(order[chunk_id] for chunk_id in batch["chunk_ids"])


def build_plan(scenario: dict[str, Any]) -> dict[str, Any]:
    """Validate input, select candidates, and produce a reproducible plan."""

    normalized = validate_scenario(scenario)
    selected, deferred, priority_order = _select_candidates(normalized)
    by_source: dict[str, list[dict[str, Any]]] = {}
    for candidate in selected:
        by_source.setdefault(candidate["source_node_id"], []).append(candidate)
    for source_id in by_source:
        by_source[source_id].sort(
            key=lambda item: (int(item["priority_rank"]), str(item["chunk_id"]))
        )

    batches: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    unscheduled: list[dict[str, Any]] = []
    for source_id in sorted(by_source):
        source_batches, source_decisions, source_unscheduled = _build_source_batches(
            normalized, source_id, by_source[source_id]
        )
        batches.extend(source_batches)
        decisions.extend(source_decisions)
        unscheduled.extend(source_unscheduled)

    priority_rank = {
        record["chunk_id"]: int(record["priority_rank"]) for record in priority_order
    }
    batches.sort(
        key=lambda item: (
            _batch_priority_rank(item, priority_rank),
            item["source_node_id"],
            item["target_node_id"],
        )
    )
    elapsed = 0.0
    for sequence, batch in enumerate(batches, start=1):
        start_seconds = elapsed
        elapsed = round(elapsed + float(batch["estimated_duration_seconds"]), 3)
        batch["sequence"] = sequence
        batch["id"] = f"B{sequence:04d}"
        batch["expected_start_seconds"] = round(start_seconds, 3)
        batch["expected_completion_seconds"] = round(elapsed, 3)
        batch["expected_start_at"] = offset_time(normalized, start_seconds)
        batch["expected_completion_at"] = offset_time(normalized, elapsed)
        batch["limit_check"] = {
            "upload_usage_bps": batch["upload_usage_bps"],
            "migration_limit_bps": batch["migration_limit_bps"],
            "sum_bps": batch["upload_usage_bps"] + batch["migration_limit_bps"],
            "uplink_limit_bps": batch["uplink_limit_bps"],
            "within_limit": (
                batch["upload_usage_bps"] + batch["migration_limit_bps"]
                <= batch["uplink_limit_bps"]
            ),
        }

    for candidate in deferred:
        unscheduled.append(candidate)
    for candidate in unscheduled:
        if candidate.get("candidate_status") != "deferred":
            candidate["candidate_status"] = "deferred"
    for record in priority_order:
        if record["chunk_id"] in {
            item["chunk_id"] for item in unscheduled
        }:
            record["candidate_status"] = "deferred"
            record["reason_code"] = next(
                item.get("reason_code", "DEFERRED")
                for item in unscheduled
                if item["chunk_id"] == record["chunk_id"]
            )
            record["reason"] = next(
                item.get("reason", "暂缓迁移")
                for item in unscheduled
                if item["chunk_id"] == record["chunk_id"]
            )

    batches_by_chunk = {
        chunk_id: batch["id"] for batch in batches for chunk_id in batch["chunk_ids"]
    }
    for record in priority_order:
        record["batch_id"] = batches_by_chunk.get(record["chunk_id"])

    nodes = node_by_id(normalized)
    current_used = {node_id: 0 for node_id in nodes}
    for chunk in normalized["chunks"]:
        current_used[chunk["node_id"]] += int(chunk["size_bytes"])
    planned_target = {node_id: 0 for node_id in nodes}
    planned_source = {node_id: 0 for node_id in nodes}
    for batch in batches:
        planned_target[batch["target_node_id"]] += int(batch["planned_bytes"])
        planned_source[batch["source_node_id"]] += int(batch["planned_bytes"])
    capacity_report = {}
    for node_id, node in nodes.items():
        capacity = int(node["capacity_bytes"])
        projected = (
            current_used[node_id]
            - planned_source[node_id]
            + planned_target[node_id]
        )
        capacity_report[node_id] = {
            "capacity_bytes": capacity,
            "current_used_bytes": current_used[node_id],
            "outgoing_planned_bytes": planned_source[node_id],
            "incoming_planned_bytes": planned_target[node_id],
            "current_plus_incoming_bytes": (
                current_used[node_id] + planned_target[node_id]
            ),
            "projected_used_bytes": projected,
            "projected_utilization": round(_ratio(projected, capacity), 6),
            "within_capacity": projected <= capacity,
            "within_current_capacity": (
                current_used[node_id] + planned_target[node_id] <= capacity
            ),
        }
    if any(
        item["incoming_planned_bytes"] > 0 and not item["within_current_capacity"]
        for item in capacity_report.values()
    ):
        raise RuntimeError("internal planner error: target capacity exceeded")

    for candidate in selected:
        chunk = next(
            item for item in normalized["chunks"] if item["id"] == candidate["chunk_id"]
        )
        candidate["size_bytes"] = int(chunk["size_bytes"])

    plan_body: dict[str, Any] = {
        "schema_version": 1,
        "seed": normalized.get("seed"),
        "timeline_start": normalized.get("timeline_start"),
        "scenario_digest": digest(normalized),
        "priority_policy": PRIORITY_POLICY,
        "priority_order": priority_order,
        "candidates": [
            record
            for record in priority_order
            if record["candidate_status"] in {"selected", "deferred"}
        ],
        "selected_candidates": [
            record for record in priority_order if record["candidate_status"] == "selected"
        ],
        "deferred": unscheduled,
        "bandwidth_decisions": decisions,
        "batches": batches,
        "capacity_report": capacity_report,
        "summary": {
            "chunk_count": len(normalized["chunks"]),
            "priority_count": len(priority_order),
            "selected_count": sum(
                1 for item in priority_order if item["candidate_status"] == "selected"
            ),
            "deferred_count": len(unscheduled),
            "not_candidate_count": sum(
                1 for item in priority_order if item["candidate_status"] == "not_candidate"
            ),
            "batch_count": len(batches),
            "planned_bytes": sum(int(batch["planned_bytes"]) for batch in batches),
            "zero_bandwidth_samples": sum(
                1 for decision in decisions if decision["migration_limit_bps"] == 0
            ),
            "all_targets_within_capacity": all(
                item["within_current_capacity"]
                for item in capacity_report.values()
                if item["incoming_planned_bytes"] > 0
            ),
        },
    }
    plan_body["plan_fingerprint"] = digest(plan_body)
    return plan_body


def plan_fingerprint(plan: dict[str, Any]) -> str:
    return digest(plan)

