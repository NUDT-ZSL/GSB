"""Post-migration balance, bandwidth, incomplete-work, and resume report."""

from __future__ import annotations

from typing import Any

from .bandwidth import available_bandwidth
from .model import chunk_by_id, node_by_id, profile_for_node
from .priority import effective_terminals, urgency_for_chunk
from .validation import validate_scenario


REASON_TEXT = {
    "TARGET_CAPACITY_EXHAUSTED": "目标节点在当前及后续容量约束下无法容纳该分片",
    "NO_BALANCING_TARGET": "不存在能降低失衡程度的目标节点",
    "NO_ACCEPTING_TARGET": "没有节点开启迁移接收",
    "ZERO_AVAILABLE_BANDWIDTH": "批次可用迁移带宽为 0，未开始或未完成传输",
    "BANDWIDTH_SERIES_EXHAUSTED": "带宽采样序列耗尽，后续分片未获限速配额",
    "INTERRUPTED_PARTIAL": "迁移被中断，仅确认了部分字节，可从此偏移续传",
    "NOT_TRANSFERRED": "批次未执行或中断发生前尚未开始该分片",
    "CHECKSUM_MISMATCH": "整片校验和不一致，已丢弃确认进度并需从 0 字节重传",
    "PAYLOAD_SHORT_READ": "源数据短读，已确认字节可续传且需重新核对",
    "NOT_EXECUTED": "断点状态不存在，计划尚未执行",
    "NOT_SCHEDULED": "分片未进入任何可执行批次",
    "SOURCE_AT_OR_BELOW_BALANCE_GOAL": "源节点已不高于再均衡目标，无需迁移",
}


def _effective_runtime(
    batch: dict[str, Any], state: dict[str, Any] | None
) -> dict[str, Any]:
    runtime = (
        (state or {}).get("batch_runtime", {}).get(batch["id"], {})
        if state
        else {}
    )
    return {
        "migration_limit_bps": int(
            runtime.get("migration_limit_bps", batch["migration_limit_bps"])
        ),
        "upload_usage_bps": int(runtime.get("upload_usage_bps", batch["upload_usage_bps"])),
        "available_bps": int(runtime.get("available_bps", batch["available_bps"])),
        "status": runtime.get("status", "not_executed"),
        "transferred_bytes": int(runtime.get("transferred_bytes", 0)),
        "reason_code": runtime.get("reason_code"),
        "revised": bool(runtime.get("revised", False)),
    }


def _reason_for_incomplete(
    chunk_id: str,
    plan: dict[str, Any],
    state: dict[str, Any] | None,
) -> tuple[str, str]:
    if state is None:
        return "NOT_EXECUTED", REASON_TEXT["NOT_EXECUTED"]
    chunk_state = state.get("chunks", {}).get(chunk_id)
    deferred = next(
        (item for item in plan.get("deferred", []) if item["chunk_id"] == chunk_id),
        None,
    )
    if chunk_state:
        if chunk_state.get("checksum_status") == "mismatch":
            return "CHECKSUM_MISMATCH", REASON_TEXT["CHECKSUM_MISMATCH"]
        if chunk_state.get("failure_reason") == "payload_short_read":
            return "PAYLOAD_SHORT_READ", REASON_TEXT["PAYLOAD_SHORT_READ"]
        batch_id = chunk_state.get("last_batch_id")
        runtime = (
            state.get("batch_runtime", {}).get(batch_id, {})
            if batch_id
            else {}
        )
        if runtime.get("status") == "skipped_zero_bandwidth":
            return "ZERO_AVAILABLE_BANDWIDTH", REASON_TEXT["ZERO_AVAILABLE_BANDWIDTH"]
        if int(chunk_state.get("confirmed_bytes", 0)) > 0:
            return "INTERRUPTED_PARTIAL", REASON_TEXT["INTERRUPTED_PARTIAL"]
        if runtime.get("status") in {"interrupted", "incomplete"}:
            return "NOT_TRANSFERRED", REASON_TEXT["NOT_TRANSFERRED"]
    if deferred:
        code = deferred.get("reason_code", "NOT_SCHEDULED")
        return code, deferred.get("reason", REASON_TEXT.get(code, "未完成"))
    return "NOT_SCHEDULED", REASON_TEXT["NOT_SCHEDULED"]


def build_report(
    scenario: dict[str, Any],
    plan: dict[str, Any],
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the final rebalance report and a per-chunk attributed resume plan."""

    if state is not None and isinstance(state.get("chunks"), list):
        state = state.get("state") if isinstance(state.get("state"), dict) else None
    normalized = validate_scenario(scenario)
    chunks = chunk_by_id(normalized)
    nodes = node_by_id(normalized)
    completed = set((state or {}).get("completed_chunks", []))
    batch_for_chunk: dict[str, dict[str, Any]] = {}
    for batch in plan.get("batches", []):
        for chunk_id in batch["chunk_ids"]:
            batch_for_chunk[chunk_id] = batch

    node_bytes = {node_id: 0 for node_id in nodes}
    node_count = {node_id: 0 for node_id in nodes}
    current_location = {chunk["id"]: chunk["node_id"] for chunk in normalized["chunks"]}
    for chunk in normalized["chunks"]:
        node_id = chunk["node_id"]
        node_bytes[node_id] += int(chunk["size_bytes"])
        node_count[node_id] += 1
    migrated_bytes = 0
    for chunk_id in sorted(completed):
        chunk = chunks.get(chunk_id)
        batch = batch_for_chunk.get(chunk_id)
        if not chunk or not batch:
            continue
        source = chunk["node_id"]
        target = batch["target_node_id"]
        if source == target:
            continue
        size = int(chunk["size_bytes"])
        node_bytes[source] -= size
        node_count[source] -= 1
        node_bytes[target] += size
        node_count[target] += 1
        current_location[chunk_id] = target
        migrated_bytes += size

    node_summary: dict[str, Any] = {}
    for node_id, node in sorted(nodes.items()):
        capacity = int(node["capacity_bytes"])
        used = max(0, node_bytes[node_id])
        node_summary[node_id] = {
            "chunk_count": max(0, node_count[node_id]),
            "used_bytes": used,
            "capacity_bytes": capacity,
            "capacity_utilization": round(used / float(capacity), 6),
            "within_capacity": used <= capacity,
        }

    batch_occupancy: list[dict[str, Any]] = []
    for batch in plan.get("batches", []):
        runtime = _effective_runtime(batch, state)
        duration = float(batch.get("estimated_duration_seconds", 0.0))
        transferred = runtime["transferred_bytes"]
        achieved = (
            transferred * 8.0 / duration
            if duration > 0
            else 0.0
        )
        batch_occupancy.append(
            {
                "batch_id": batch["id"],
                "sequence": batch["sequence"],
                "source_node_id": batch["source_node_id"],
                "target_node_id": batch["target_node_id"],
                "chunk_ids": list(batch["chunk_ids"]),
                "planned_bytes": int(batch["planned_bytes"]),
                "transferred_bytes": transferred,
                "uplink_limit_bps": int(batch["uplink_limit_bps"]),
                "upload_usage_bps": runtime["upload_usage_bps"],
                "migration_limit_bps": runtime["migration_limit_bps"],
                "combined_occupied_bps": (
                    runtime["upload_usage_bps"] + runtime["migration_limit_bps"]
                ),
                "within_bandwidth_limit": (
                    runtime["upload_usage_bps"] + runtime["migration_limit_bps"]
                    <= int(batch["uplink_limit_bps"])
                ),
                "achieved_average_bps": round(achieved, 3),
                "transferred_ratio": round(
                    transferred / float(batch["planned_bytes"]), 6
                )
                if int(batch["planned_bytes"])
                else 0.0,
                "status": runtime["status"],
                "revised_by_event": runtime["revised"],
            }
        )

    incomplete_ids: set[str] = set()
    for candidate in plan.get("candidates", []):
        if candidate["chunk_id"] not in completed:
            incomplete_ids.add(candidate["chunk_id"])
    for record in plan.get("priority_order", []):
        if (
            record.get("candidate_status") in {"selected", "deferred"}
            and record["chunk_id"] not in completed
        ):
            incomplete_ids.add(record["chunk_id"])

    terminals = (
        (state or {}).get("terminal_states")
        if state and state.get("terminal_states")
        else effective_terminals(normalized)
    )
    incomplete: list[dict[str, Any]] = []
    for chunk_id in sorted(incomplete_ids):
        chunk = chunks[chunk_id]
        batch = batch_for_chunk.get(chunk_id)
        chunk_state = (state or {}).get("chunks", {}).get(chunk_id, {})
        deferred = next(
            (item for item in plan.get("deferred", []) if item["chunk_id"] == chunk_id),
            None,
        )
        target_id = (
            batch["target_node_id"]
            if batch
            else (deferred or {}).get("target_node_id")
        )
        urgency = urgency_for_chunk(chunk, terminals.get(chunk.get("terminal_id")))
        reason_code, reason = _reason_for_incomplete(chunk_id, plan, state)
        confirmed = int(chunk_state.get("confirmed_bytes", 0))
        if reason_code in {"CHECKSUM_MISMATCH", "NOT_EXECUTED"}:
            resume_offset = 0
        else:
            resume_offset = min(confirmed, int(chunk["size_bytes"]))
        incomplete.append(
            {
                "chunk_id": chunk_id,
                "source_node_id": chunk["node_id"],
                "target_node_id": target_id,
                "size_bytes": int(chunk["size_bytes"]),
                "confirmed_bytes": confirmed,
                "resume_from_byte": resume_offset,
                "remaining_bytes": int(chunk["size_bytes"]) - resume_offset,
                "checksum_status": chunk_state.get("checksum_status", "pending"),
                "urgency_score": urgency["urgency_score"],
                "urgency_level": urgency["urgency_level"],
                "reason_code": reason_code,
                "reason": reason,
                "batch_id": batch["id"] if batch else None,
            }
        )

    groups: dict[tuple[str, str | None], list[dict[str, Any]]] = {}
    for item in incomplete:
        groups.setdefault((item["source_node_id"], item["target_node_id"]), []).append(item)
    resume_batches: list[dict[str, Any]] = []
    for resume_index, ((source_id, target_id), items) in enumerate(
        sorted(groups.items(), key=lambda pair: (pair[0][0], str(pair[0][1]))),
        start=1,
    ):
        original_batch = next(
            (
                batch
                for batch in plan.get("batches", [])
                if batch["source_node_id"] == source_id
                and batch["target_node_id"] == target_id
                and any(item["chunk_id"] in batch["chunk_ids"] for item in items)
            ),
            None,
        )
        if original_batch:
            runtime = _effective_runtime(original_batch, state)
            limit = runtime["migration_limit_bps"]
            upload = runtime["upload_usage_bps"]
            uplink = int(original_batch["uplink_limit_bps"])
            batch_seconds = float(original_batch["batch_seconds"])
        else:
            profile = profile_for_node(normalized, source_id)
            uplink = int(profile["uplink_limit_bps"])
            upload = int(
                (
                    state
                    or {}
                ).get("node_upload_adjustments_bps", {}).get(source_id, 0)
            )
            budget = available_bandwidth(
                uplink,
                max(0, upload),
                float(profile["migration_reserve_ratio"]),
            )
            limit = budget["migration_limit_bps"]
            batch_seconds = float(profile["batch_seconds"])
        remaining_bytes = sum(int(item["remaining_bytes"]) for item in items)
        duration = (
            remaining_bytes * 8.0 / float(limit) if limit > 0 else None
        )
        resume_batches.append(
            {
                "resume_batch_id": f"R{resume_index:04d}",
                "source_node_id": source_id,
                "target_node_id": target_id,
                "chunk_count": len(items),
                "remaining_bytes": remaining_bytes,
                "migration_limit_bps": limit,
                "upload_usage_bps": upload,
                "uplink_limit_bps": uplink,
                "within_bandwidth_limit": upload + limit <= uplink,
                "batch_seconds": batch_seconds,
                "estimated_remaining_seconds": (
                    round(duration, 3) if duration is not None else None
                ),
                "blocked": limit <= 0 or target_id is None,
                "needs_target": target_id is None,
                "items": items,
            }
        )

    deferred_count = sum(
        1
        for record in plan.get("priority_order", [])
        if record.get("candidate_status") == "deferred"
    )
    checksum_failures = sum(
        1
        for item in incomplete
        if item["reason_code"] == "CHECKSUM_MISMATCH"
    )
    planned_ids = {
        chunk_id for batch in plan.get("batches", []) for chunk_id in batch["chunk_ids"]
    }
    status = (state or {}).get("status", "not_executed")
    if status == "complete" and incomplete:
        status = "complete_with_deferred"
    report_body: dict[str, Any] = {
        "schema_version": 1,
        "scenario_digest": plan.get("scenario_digest"),
        "plan_fingerprint": plan.get("plan_fingerprint"),
        "status": status,
        "summary": {
            "total_chunks": len(normalized["chunks"]),
            "planned_migrations": len(planned_ids),
            "completed_migrations": len(planned_ids & completed),
            "migrated_bytes": migrated_bytes,
            "incomplete_count": len(incomplete),
            "deferred_count": deferred_count,
            "checksum_failure_count": checksum_failures,
            "completion_ratio": round(
                len(planned_ids & completed) / float(len(planned_ids)), 6
            )
            if planned_ids
            else 1.0,
            "all_target_capacities_within_limit": all(
                item["within_capacity"] for item in node_summary.values()
            ),
            "all_batch_bandwidths_within_limit": all(
                item["within_bandwidth_limit"] for item in batch_occupancy
            ),
        },
        "nodes": node_summary,
        "batch_bandwidth_occupancy": batch_occupancy,
        "completed_chunks": sorted(completed),
        "incomplete_chunks": incomplete,
        "resume_plan": {
            "batch_count": len(resume_batches),
            "batches": resume_batches,
            "policy": (
                "按已持久化的 confirmed_bytes 偏移续传；已校验完成的分片不再进入计划"
            ),
        },
        "node_chunk_locations": {
            chunk_id: current_location[chunk_id] for chunk_id in sorted(current_location)
        },
    }
    report_body["report_digest"] = _report_digest(report_body)
    return report_body


def _report_digest(value: dict[str, Any]) -> str:
    from .model import digest

    body = dict(value)
    body.pop("report_digest", None)
    return digest(body)

