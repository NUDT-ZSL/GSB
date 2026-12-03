"""迁移批次划分与逐批副本可用性风险模拟。"""
from __future__ import annotations

from .model import TIER_FRAGILE_SINGLE_COPY

RESIDUE_EXCEEDS_WATERMARK = "exceeds_watermark"
RESIDUE_WINDOW_EXHAUSTED = "window_exhausted"
RESIDUE_RISK_BLOCKED = "availability_risk_blocked"
RESIDUE_RISK_COLLATERAL = "blocked_with_risk_batch"

ADVICE_EXPAND_REPLICA = "先在其他分发节点扩充该分片副本，再重新排程迁移"
ADVICE_DEFER_MAINTENANCE = "延后本次维护窗口，待窗口容量充足后再迁"
ADVICE_SPLIT_WATERMARK = "调高维护节点批次水印或拆分副本后再迁"

SECONDS_ROUND = 3


def plan_batches(items, config):
    """按水印上限与窗口长度把待迁副本贪心划入批次。

    脆弱单副本分片（驱逐分层最末）强制进入独立尾批，避免与安全副本混批
    造成连坐阻断。无法入批的副本直接进入残留清单，每条副本至多出现一次。
    任何已产出批次都同时满足水印与窗口约束。
    """
    watermark = config["batch_byte_watermark"]
    window_seconds = config["window_seconds"]
    bandwidth = config["migration_bandwidth_bps"]

    batches = []
    residues = []
    current = None
    planned_elapsed = 0.0

    def open_batch(fragile_only):
        return {
            "batch_id": f"B{len(batches) + 1:03d}",
            "shard_ids": [],
            "items": [],
            "bytes": 0,
            "estimated_seconds": 0.0,
            "fragile_only": fragile_only,
            "window_remaining_before_seconds": round(
                window_seconds - planned_elapsed, SECONDS_ROUND),
            "fits_watermark": True,
            "fits_window": True,
        }

    def seal(batch):
        batch["fits_watermark"] = batch["bytes"] <= watermark
        batch["fits_window"] = (
            planned_elapsed + batch["estimated_seconds"] <= window_seconds)

    for item in items:
        sid = item["shard_id"]
        size = item["size_bytes"]
        is_fragile = item["tier"] == TIER_FRAGILE_SINGLE_COPY

        if size > watermark:
            residues.append(_residue(
                item, RESIDUE_EXCEEDS_WATERMARK, ADVICE_SPLIT_WATERMARK,
                f"单副本 {size} 字节超过批次水印上限 {watermark} 字节，任何批次都无法容纳"))
            continue

        duration = round(size / bandwidth, SECONDS_ROUND)
        if current is None:
            current = open_batch(is_fragile)
        elif is_fragile and not current["fragile_only"]:
            # 脆弱分片不得与可安全迁出的副本混入同一批次，先封存当前批次
            seal(current)
            batches.append(current)
            planned_elapsed = round(
                planned_elapsed + current["estimated_seconds"], SECONDS_ROUND)
            current = open_batch(True)

        exceeds_watermark = current["bytes"] + size > watermark
        exceeds_window = planned_elapsed + current["estimated_seconds"] + duration > window_seconds
        if current["items"] and (exceeds_watermark or exceeds_window):
            seal(current)
            batches.append(current)
            planned_elapsed = round(
                planned_elapsed + current["estimated_seconds"], SECONDS_ROUND)
            current = open_batch(is_fragile)

        # 新开批次仍无法在窗口内容纳，说明窗口已耗尽，直接判残留
        if planned_elapsed + duration > window_seconds:
            residues.append(_residue(
                item, RESIDUE_WINDOW_EXHAUSTED, ADVICE_DEFER_MAINTENANCE,
                f"窗口剩余 {round(window_seconds - planned_elapsed, SECONDS_ROUND)} 秒，"
                f"该副本迁移需 {duration} 秒，窗口约束无法满足"))
            if current is not None and not current["items"]:
                current = None
            continue

        current["shard_ids"].append(sid)
        current["items"].append(item)
        current["bytes"] += size
        current["estimated_seconds"] = round(
            current["estimated_seconds"] + duration, SECONDS_ROUND)

    if current is not None and current["items"]:
        seal(current)
        batches.append(current)

    for index, batch in enumerate(batches):
        cumulative = sum(b["estimated_seconds"] for b in batches[:index + 1])
        remaining = round(window_seconds - cumulative, SECONDS_ROUND)
        batch["cumulative_seconds"] = round(cumulative, SECONDS_ROUND)
        batch["window_remaining_after_seconds"] = remaining
        batch["window_comparison"] = (
            f"批次预估 {batch['estimated_seconds']} 秒，累计 {batch['cumulative_seconds']} 秒，"
            f"窗口剩余 {remaining} 秒 -> "
            + ("窗口内可完成" if remaining >= 0 else "超出窗口"))
    return batches, residues


def simulate_availability(planned_batches, residues, view):
    """逐批推进副本归属视图，模拟迁移期间请求是否仍能命中。

    风险批次（执行后某分片可用副本归零）整体阻断：批次内全部副本转入残留，
    且不更新归属视图，保证后续批次基于真实可用状态继续核对。
    """
    membership = {sid: set(nodes) for sid, nodes in view["membership"].items()}
    maintenance_node = view["maintenance_node"]
    heat = view["heat"]
    live_elapsed = 0.0
    executed_batches = []
    blocked_batches = []

    for batch in planned_batches:
        risks = []
        for item in batch["items"]:
            sid = item["shard_id"]
            if maintenance_node in membership.get(sid, set()) and len(membership[sid]) == 1:
                risks.append({
                    "shard_id": sid,
                    "requests_per_window": heat.get(sid, 0),
                    "heat_band": item["heat_band"],
                    "tier_label": item["tier_label"],
                    "available_after": 0,
                    "attribution": (
                        f"分片 {sid} 在维护节点 {maintenance_node} 上是唯一可用副本，"
                        "批次迁出后无任何节点持有该分片，请求将无法命中；"
                        "必须先扩充副本或延后维护"),
                })

        window_remaining = round(
            view["config"]["window_seconds"] - live_elapsed - batch["estimated_seconds"],
            SECONDS_ROUND)
        batch["risk"] = {
            "is_risk_batch": bool(risks),
            "risk_shards": risks,
            "window_remaining_if_executed_seconds": window_remaining,
        }

        if risks:
            batch["decision"] = "blocked"
            blocked_batches.append(batch["batch_id"])
            for item in batch["items"]:
                reason = RESIDUE_RISK_BLOCKED if item["is_fragile"] else RESIDUE_RISK_COLLATERAL
                residues.append(_residue(
                    item, reason, ADVICE_EXPAND_REPLICA,
                    f"所在批次 {batch['batch_id']} 含脆弱单副本分片，逐批模拟判定执行后"
                    "存在请求落空，整批阻断；需先扩充副本再排程"))
            continue

        batch["decision"] = "executed"
        for item in batch["items"]:
            membership[item["shard_id"]].discard(maintenance_node)
        live_elapsed = round(live_elapsed + batch["estimated_seconds"], SECONDS_ROUND)
        executed_batches.append(batch["batch_id"])

    final_view = {sid: sorted(nodes) for sid, nodes in membership.items()}
    return executed_batches, blocked_batches, final_view, residues


def verify_final_view(executed_batches, residues, view, final_view):
    """核对全部批次执行后维护节点上不存在未标记的必需副本。"""
    maintenance_node = view["maintenance_node"]
    residue_ids = {entry["shard_id"] for entry in residues}
    still_on_maintenance = sorted(
        sid for sid, nodes in final_view.items() if maintenance_node in nodes)
    unmarked = sorted(sid for sid in still_on_maintenance if sid not in residue_ids)
    return {
        "maintenance_node": maintenance_node,
        "shards_remaining_on_maintenance": still_on_maintenance,
        "residue_shard_ids": sorted(residue_ids),
        "unmarked_required_replicas": unmarked,
        "passed": not unmarked,
        "detail": (
            "维护节点上剩余副本全部已在残留清单中标记，无未标记必需副本"
            if not unmarked
            else f"维护节点存在未标记必需副本：{unmarked}"),
    }


def _residue(item, reason_code, advice, basis):
    return {
        "shard_id": item["shard_id"],
        "node_id": item["node_id"],
        "size_bytes": item["size_bytes"],
        "requests_per_window": item["requests_per_window"],
        "actual_replicas": item["actual_replicas"],
        "is_fragile": item["is_fragile"],
        "tier_label": item["tier_label"],
        "eviction_rank": item["eviction_rank"],
        "reason_code": reason_code,
        "recommended_action": advice,
        "decision_basis": basis,
    }
