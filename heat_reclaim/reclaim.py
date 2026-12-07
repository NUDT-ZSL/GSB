"""需求 4：容量上限约束下的可回收选取与回收后容量核算。

可回收全集 = 属于已过保留窗口会话、且不在保护闭包内的分片；按分片自身最后
活动逻辑时刻由旧到新排序。容量账目同时给出：
- 回收全集后的核算（是否回到上限内、剩余缺口）；
- 按旧→新累计达到“需释放字节”的最小前缀（容量达标首批）；
- 回收后仍占用容量的互斥构成分区与按保护来源的归因拆分。
受保护分片永远不会进入可回收清单。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .catalog import Catalog
from .closure import Protection
from .expiry import ExpiryResult
from .timeutil import parse_time


@dataclass
class ReclaimPlan:
    reclaim_shards: list[dict[str, Any]]
    reclaim_ids: list[str]
    capacity: dict[str, Any]
    accounting: dict[str, Any]
    selection_trace: list[dict[str, Any]]
    targeted_shard_ids: list[str]
    partition: dict[str, dict[str, Any]]
    source_attribution: dict[str, dict[str, Any]]
    decisions: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "heat-reclaim/reclaim-plan/v1",
            "reclaimable_count": len(self.reclaim_ids),
            "reclaimable_bytes": self.accounting["reclaimable_bytes"],
            "reclaim_ids": list(self.reclaim_ids),
            "reclaim_list_ordered_oldest_first": self.reclaim_shards,
            "capacity_accounting": self.accounting,
            "selection_trace": self.selection_trace,
            "capacity_targeted_first_batch": self.targeted_shard_ids,
            "remaining_occupancy_partition": self.partition,
            "remaining_occupancy_by_protection_source": self.source_attribution,
            "note": (
                "reclaim_list 为全部安全可回收分片（过期且无保护）；"
                "capacity_targeted_first_batch 为按旧到新累计满足容量上限的最小前缀；"
                "任何受保护分片均不在 reclaim_list 中。"
            ),
        }


def _source_kinds(sources: list[dict[str, Any]]) -> tuple[bool, bool]:
    has_object = any(s["kind"] == "object" for s in sources)
    has_policy = any(s["kind"] == "policy" for s in sources)
    return has_object, has_policy


def build_reclaim_plan(
    catalog: Catalog,
    protection: Protection,
    expiry: ExpiryResult,
    capacity_doc: dict[str, Any],
) -> ReclaimPlan:
    cap_bytes = int(capacity_doc["capacity_bytes"])
    as_of = parse_time(capacity_doc["as_of"])
    expired_ids = expiry.expired_set()

    candidates: list[tuple[Any, str]] = []
    for shard_id, shard in catalog.shards.items():
        if shard.session_id not in expired_ids:
            continue
        if protection.is_protected(shard_id):
            continue
        candidates.append((shard.last_active_at, shard_id))
    # 旧到新；同时刻按 shard_id 保证确定性。
    candidates.sort(key=lambda item: (item[0], item[1]))

    reclaim_shards: list[dict[str, Any]] = []
    reclaim_ids: list[str] = []
    trace: list[dict[str, Any]] = []
    cumulative = 0
    for rank, (_moment, shard_id) in enumerate(candidates, start=1):
        shard = catalog.shards[shard_id]
        session = expiry.sessions[shard.session_id]
        cumulative += shard.bytes
        entry = {
            "rank": rank,
            "shard_id": shard_id,
            "session_id": shard.session_id,
            "station_id": shard.station_id,
            "shard_index": shard.shard_index,
            "bytes": shard.bytes,
            "last_active_at": shard.last_active_at.isoformat().replace("+00:00", "Z"),
            "session_last_active_at": session.last_active_at,
            "retention_deadline": session.retention_deadline,
            "cumulative_reclaim_bytes": cumulative,
            "reason": (
                f"会话 {shard.session_id} 已超过保留窗口（截止 {session.retention_deadline}，"
                f"评估时刻 {expiry.as_of.strftime('%Y-%m-%dT%H:%M:%SZ')}），"
                "且该分片不在对象引用闭包与策略保护关系内，可安全回收"
            ),
        }
        reclaim_shards.append(entry)
        reclaim_ids.append(shard_id)
        trace.append(
            {
                "rank": rank,
                "shard_id": shard_id,
                "bytes": shard.bytes,
                "cumulative_bytes": cumulative,
            }
        )

    used_bytes = sum(s.bytes for s in catalog.shards.values())
    reclaimable_bytes = sum(catalog.shards[sid].bytes for sid in reclaim_ids)
    post_used = used_bytes - reclaimable_bytes
    gap_bytes = max(0, post_used - cap_bytes)
    slack_bytes = cap_bytes - post_used
    required_reclaim = max(0, used_bytes - cap_bytes)

    # 容量达标最小前缀（旧到新累计）。
    targeted: list[str] = []
    prefix_bytes = 0
    for entry in reclaim_shards:
        targeted.append(entry["shard_id"])
        prefix_bytes += entry["bytes"]
        if prefix_bytes >= required_reclaim:
            break
    if required_reclaim == 0:
        targeted = []

    accounting = {
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "capacity_bytes": cap_bytes,
        "current_used_bytes": used_bytes,
        "reclaimable_shard_count": len(reclaim_ids),
        "reclaimable_bytes": reclaimable_bytes,
        "required_reclaim_bytes_to_meet_cap": required_reclaim,
        "targeted_first_batch_bytes": prefix_bytes if targeted else 0,
        "after_reclaim_used_bytes": post_used,
        "after_reclaim_slack_bytes": slack_bytes if slack_bytes >= 0 else 0,
        "after_reclaim_gap_bytes": gap_bytes,
        "compliant_after_full_reclaim": post_used <= cap_bytes,
        "gap_branch": gap_bytes > 0,
    }

    # 回收后剩余占用的互斥分区与按来源归因。
    partition = {
        "protected_by_object_reference": {"bytes": 0, "shard_count": 0, "description": "被已提交遥测对象引用闭包保护（可能同时受策略保护）"},
        "protected_by_policy_only": {"bytes": 0, "shard_count": 0, "description": "无对象引用、仅被保留策略规则保护"},
        "retained_within_window": {"bytes": 0, "shard_count": 0, "description": "未受保护且会话仍在保留窗口内"},
    }
    attribution: dict[str, dict[str, Any]] = {}

    for shard_id, shard in catalog.shards.items():
        if shard_id in set(reclaim_ids):
            continue
        sources = protection.sources_of(shard_id)
        has_object, has_policy = _source_kinds(sources)
        if has_object:
            bucket = partition["protected_by_object_reference"]
        elif has_policy:
            bucket = partition["protected_by_policy_only"]
        else:
            bucket = partition["retained_within_window"]
        bucket["bytes"] += shard.bytes
        bucket["shard_count"] += 1

        for source in sources:
            key = f"{source['kind']}:{source['source_id']}"
            attr = attribution.setdefault(
                key,
                {
                    "kind": source["kind"],
                    "source_id": source["source_id"],
                    "policy_version": source.get("version"),
                    "bytes": 0,
                    "shard_count": 0,
                    "shard_ids": [],
                },
            )
            attr["bytes"] += shard.bytes
            attr["shard_count"] += 1
            attr["shard_ids"].append(shard_id)

    for attr in attribution.values():
        attr["shard_ids"] = sorted(attr["shard_ids"])
    attribution = dict(sorted(attribution.items()))

    decisions = build_shard_decisions(catalog, protection, expiry, reclaim_ids)

    return ReclaimPlan(
        reclaim_shards=reclaim_shards,
        reclaim_ids=reclaim_ids,
        capacity={
            "capacity_bytes": cap_bytes,
            "as_of": accounting["as_of"],
        },
        accounting=accounting,
        selection_trace=trace,
        targeted_shard_ids=targeted,
        partition=partition,
        source_attribution=attribution,
        decisions=decisions,
    )


def build_shard_decisions(
    catalog: Catalog,
    protection: Protection,
    expiry: ExpiryResult,
    reclaim_ids: list[str],
) -> dict[str, dict[str, Any]]:
    """逐分片裁决：reclaim / retain + 原因码 + 完整保护来源与过期依据。"""
    reclaim_set = set(reclaim_ids)
    decisions: dict[str, dict[str, Any]] = {}
    for shard_id, shard in catalog.shards.items():
        session = expiry.sessions[shard.session_id]
        sources = protection.sources_of(shard_id)
        has_object, has_policy = _source_kinds(sources)
        is_reclaim = shard_id in reclaim_set

        if is_reclaim:
            decision = "reclaim"
            reason_code = "RECLAIM_EXPIRED_UNPROTECTED"
            reason = (
                f"裁决回收：会话已过保留窗口（截止 {session.retention_deadline}），"
                "分片无任何对象/策略保护来源"
            )
        elif has_object and has_policy:
            decision = "retain"
            reason_code = "RETAIN_MULTI_SOURCE_PROTECTED"
            reason = "裁决保留：同时被已提交遥测对象引用闭包与保留策略保护，多处来源全部列明"
        elif has_object:
            decision = "retain"
            reason_code = "RETAIN_OBJECT_REFERENCE"
            reason = "裁决保留：被已完成遥测对象声明的分片引用闭包覆盖，删除将破坏对象完整性"
        elif has_policy:
            decision = "retain"
            reason_code = "RETAIN_POLICY_RULE"
            reason = "裁决保留：命中保留策略规则，策略版本化保护，禁止回收"
        else:
            decision = "retain"
            reason_code = "RETAIN_WITHIN_RETENTION_WINDOW"
            reason = (
                f"裁决保留：会话最后活动 {session.last_active_at} 仍在保留窗口内"
                f"（截止 {session.retention_deadline}），尚未到可回收时点"
            )

        decisions[shard_id] = {
            "shard_id": shard_id,
            "session_id": shard.session_id,
            "station_id": shard.station_id,
            "shard_index": shard.shard_index,
            "bytes": shard.bytes,
            "last_active_at": shard.last_active_at.isoformat().replace("+00:00", "Z"),
            "decision": decision,
            "reason_code": reason_code,
            "reason": reason,
            "expired": session.expired,
            "session_disposition": session.disposition,
            "retention_deadline": session.retention_deadline,
            "expiry_basis": session.expiry_basis,
            "protected": bool(sources),
            "protection_sources": sources,
            "overwrite_count": shard.overwrite_count,
            "report_count": shard.report_count,
        }
    return decisions
