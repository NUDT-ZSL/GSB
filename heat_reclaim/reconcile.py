"""与既有推送记录对账。

两类既有推送：
- ``kind=session_report``：终端/平台此前推送的会话分片汇总，与当前归一目录
  比对分片集合、数量与字节数，输出 matched / drift。
- ``kind=reclaim_plan``：此前已推送的回收清单，逐条核对其中分片在本次裁决
  下是否仍可回收；若已变为受保护（对象引用或策略变更），给出 push_conflict
  并定位保护来源，避免按旧推送执行误删。
"""
from __future__ import annotations

from typing import Any

from .catalog import Catalog
from .reclaim import ReclaimPlan


def reconcile_push_records(
    catalog: Catalog,
    plan: ReclaimPlan,
    pushes: list[dict[str, Any]],
) -> dict[str, Any]:
    reclaim_set = set(plan.reclaim_ids)
    decisions = plan.decisions
    entries: list[dict[str, Any]] = []
    matched = 0
    drift = 0
    conflict_pushes = 0
    conflicting_shards = 0

    for push in sorted(pushes, key=lambda p: str(p.get("pushed_at", ""))):
        kind = push.get("kind", "session_report")
        push_id = push.get("push_id")
        if kind == "session_report":
            entry = _reconcile_session_report(push, catalog)
        elif kind == "reclaim_plan":
            entry = _reconcile_reclaim_plan(push, reclaim_set, decisions)
        else:
            entry = {
                "push_id": push_id,
                "kind": kind,
                "status": "unsupported_kind",
                "detail": f"暂不支持的推送类型 {kind}",
            }
        entries.append(entry)
        if entry["status"] == "matched":
            matched += 1
        elif entry["status"] == "drift":
            drift += 1
        if entry["status"] == "push_conflict":
            conflict_pushes += 1
            conflicting_shards += len(entry.get("conflicting_shards", []))

    ok = conflict_pushes == 0
    return {
        "schema": "heat-reclaim/reconciliation/v1",
        "push_record_count": len(pushes),
        "matched_count": matched,
        "drift_count": drift,
        "push_conflict_count": conflict_pushes,
        "conflicting_shard_count": conflicting_shards,
        "conclusion": (
            "PASS：既有推送记录与本次裁决可对账，无过期回收推送冲突"
            if ok
            else "ATTENTION：存在与当前保护/裁决冲突的历史回收推送，需人工复核后再执行"
        ),
        "ok": ok,
        "entries": entries,
    }


def _reconcile_session_report(
    push: dict[str, Any], catalog: Catalog
) -> dict[str, Any]:
    session_id = push.get("session_id")
    session = catalog.sessions.get(str(session_id)) if session_id else None
    reported_ids = [str(x) for x in (push.get("shard_ids") or [])]
    reported_count = push.get("shard_count")
    reported_bytes = push.get("total_bytes")

    if session is None:
        return {
            "push_id": push.get("push_id"),
            "kind": "session_report",
            "session_id": session_id,
            "status": "unknown_session",
            "detail": f"推送记录中的会话 {session_id} 在当前会话目录中不存在",
        }

    current_ids = sorted(session.shards)
    reported_set = set(reported_ids)
    current_set = set(current_ids)
    missing_now = sorted(reported_set - current_set)
    new_since_push = sorted(current_set - reported_set)
    count_ok = reported_count is None or int(reported_count) == session.shard_count
    bytes_ok = reported_bytes is None or int(reported_bytes) == session.total_bytes
    ids_ok = not reported_ids or reported_set == current_set

    if ids_ok and count_ok and bytes_ok:
        status = "matched"
        detail = (
            f"推送汇总与当前目录一致：{session.shard_count} 个分片、"
            f"{session.total_bytes} 字节，最后活动 {session.last_active_at.isoformat().replace('+00:00', 'Z')}"
        )
    else:
        status = "drift"
        detail = (
            f"推送后目录发生变化：推送分片 {len(reported_ids)} 个/声明 {reported_count} 条/"
            f"{reported_bytes} 字节；当前 {session.shard_count} 个/{session.total_bytes} 字节；"
            f"推送后新增分片 {new_since_push}，推送中有而目录无 {missing_now}"
        )
    return {
        "push_id": push.get("push_id"),
        "kind": "session_report",
        "session_id": session_id,
        "pushed_at": push.get("pushed_at"),
        "status": status,
        "detail": detail,
        "reported": {
            "shard_count": reported_count,
            "total_bytes": reported_bytes,
            "shard_ids": reported_ids,
        },
        "current": {
            "shard_count": session.shard_count,
            "total_bytes": session.total_bytes,
            "shard_ids": current_ids,
            "last_active_at": session.last_active_at.isoformat().replace("+00:00", "Z"),
            "overwrite_count": session.total_overwrite_count,
        },
        "new_since_push": new_since_push,
        "missing_in_current": missing_now,
    }


def _reconcile_reclaim_plan(
    push: dict[str, Any],
    reclaim_set: set[str],
    decisions: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    planned_ids = [str(x) for x in (push.get("shard_ids") or [])]
    conflicts: list[dict[str, Any]] = []
    still_reclaimable: list[str] = []
    unknown: list[str] = []
    for shard_id in planned_ids:
        decision = decisions.get(shard_id)
        if decision is None:
            unknown.append(shard_id)
            continue
        if decision["decision"] == "reclaim" and shard_id in reclaim_set:
            still_reclaimable.append(shard_id)
        else:
            conflicts.append(
                {
                    "shard_id": shard_id,
                    "current_decision": decision["decision"],
                    "reason_code": decision["reason_code"],
                    "protection_sources": decision["protection_sources"],
                    "detail": (
                        f"历史推送回收清单含 {shard_id}，但本次裁决为 "
                        f"{decision['decision']}（{decision['reason_code']}）"
                    ),
                }
            )
    status = "push_conflict" if conflicts else ("matched" if planned_ids else "empty_plan")
    return {
        "push_id": push.get("push_id"),
        "kind": "reclaim_plan",
        "plan_id": push.get("plan_id"),
        "pushed_at": push.get("pushed_at"),
        "status": status,
        "detail": (
            f"历史回收推送 {push.get('plan_id', push.get('push_id'))} 含 {len(planned_ids)} 个分片："
            f"{len(still_reclaimable)} 个仍可回收，{len(conflicts)} 个现已受保护/未过期不得回收"
        ),
        "planned_shard_ids": planned_ids,
        "still_reclaimable": still_reclaimable,
        "conflicting_shards": conflicts,
        "unknown_shards": unknown,
    }
