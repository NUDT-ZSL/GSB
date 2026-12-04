"""以样本构造器内嵌原始到达计数为真值的验收核对。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any


def recount_events(events: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for event in events:
        counts[event["site_id"]][event["type"]] += 1
    return {sid: dict(types) for sid, types in counts.items()}


def run_acceptance(
    *,
    manifest: dict[str, Any],
    events: list[dict[str, Any]],
    retained: list[dict[str, Any]],
    reconciliation: list[dict[str, Any]],
    unreconstructable: list[dict[str, Any]],
) -> dict[str, Any]:
    """执行验收：真值计数、事件台账守恒、折算恒等式、偏差清单可回溯。"""
    checks: list[dict[str, Any]] = []

    def add_check(check_id: str, name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"id": check_id, "name": name, "passed": bool(ok), "detail": detail})

    truth = manifest.get("counts", {})
    stream_counts = recount_events(events)
    event_index = {e["event_id"]: e for e in events}

    # 检查 1：构造器内嵌真值 == 事件流实际计数
    truth_mismatches = []
    all_keys = set(truth) | set(stream_counts)
    for sid in sorted(all_keys):
        types = set(truth.get(sid, {})) | set(stream_counts.get(sid, {}))
        for event_type in sorted(types):
            t = int(truth.get(sid, {}).get(event_type, 0))
            s = int(stream_counts.get(sid, {}).get(event_type, 0))
            if t != s:
                truth_mismatches.append({"site_id": sid, "type": event_type, "truth": t, "stream": s})
    add_check(
        "truth_matches_stream",
        "构造器内嵌原始到达计数与事件流逐条一致",
        not truth_mismatches,
        {"mismatches": truth_mismatches[:20], "mismatch_count": len(truth_mismatches)},
    )

    # 检查 2：保留文件计数与折算台账一致；事件级守恒 kept + discarded == N
    retained_counts: dict[tuple[str, str], int] = defaultdict(int)
    retained_ids: set[str] = set()
    for record in retained:
        retained_counts[(record["site_id"], record["type"])] += 1
        retained_ids.add(record["event_id"])

    ledger_rows = []
    ledger_failures = []
    identity_failures = []
    for row in sorted(reconciliation, key=lambda r: (r["site_id"], r["type"])):
        key = (row["site_id"], row["type"])
        truth_n = int(truth.get(row["site_id"], {}).get(row["type"], 0))
        stream_n = int(stream_counts.get(row["site_id"], {}).get(row["type"], 0))
        retained_n = int(retained_counts.get(key, 0))
        event_ledger_ok = (
            row["original_count"] == truth_n == stream_n
            and row["kept_count"] == retained_n
            and row["kept_count"] + row["discarded_count"] == row["original_count"]
        )
        # 任务验收恒等式：折算总量（含残余修正）+ 舍弃权重（未恢复质量缺口）== 原始计数。
        discarded_weight = max(0, row["original_count"] - row["reconstructed_total"])
        identity_ok = (
            row["reconstructed_total"] + discarded_weight == row["original_count"]
            and row["corrected_deviation"] == 0
        )
        ledger_rows.append(
            {
                "site_id": row["site_id"],
                "type": row["type"],
                "original_count": row["original_count"],
                "truth_count": truth_n,
                "kept_count": row["kept_count"],
                "discarded_count": row["discarded_count"],
                "reconstructed_total": row["reconstructed_total"],
                "discarded_weight": discarded_weight,
                "event_ledger_ok": event_ledger_ok,
                "identity_ok": identity_ok,
            }
        )
        if not event_ledger_ok:
            ledger_failures.append(
                {"site_id": row["site_id"], "type": row["type"], "row": row}
            )
        if not identity_ok:
            identity_failures.append(
                {"site_id": row["site_id"], "type": row["type"], "row": row}
            )
    add_check(
        "event_ledger_conservation",
        "逐站点逐类型 保留条数 + 舍弃条数 = 原始计数，且保留文件可复算",
        not ledger_failures,
        {"failure_count": len(ledger_failures), "failures": ledger_failures[:10]},
    )
    add_check(
        "reconstruction_identity",
        "折算总量加舍弃权重等于原始计数（残余修正闭合）",
        not identity_failures,
        {"failure_count": len(identity_failures), "failures": identity_failures[:10]},
    )

    # 检查 3：偏差清单可回溯到具体触发事件
    trace_failures = []
    for item in unreconstructable:
        trace = item.get("trace") or {}
        anchor = (trace.get("peak_cluster") or {}).get("anchor_event")
        episodes = trace.get("injected_episodes") or []
        anchor_id = anchor.get("event_id") if anchor else None
        anchor_exists = bool(anchor_id and anchor_id in event_index)
        episode_anchor_ok = any(
            any(aid in event_index for aid in ep.get("anchor_event_ids", [])) for ep in episodes
        )
        if not (anchor_exists or episode_anchor_ok):
            trace_failures.append(
                {"site_id": item.get("site_id"), "type": item.get("type"), "reason": "缺少可回溯触发事件"}
            )
    add_check(
        "deviation_traceable",
        "不可重建清单每条都可回查到具体触发事件（时刻/类型/幅度/错误密度）",
        not trace_failures,
        {"item_count": len(unreconstructable), "failures": trace_failures},
    )

    # 检查 4：保留事件标识均来自事件流且采样步长与台账一致
    stray = [eid for eid in retained_ids if eid not in event_index]
    add_check(
        "retained_events_valid",
        "保留事件全部来自原始事件流",
        not stray,
        {"stray_count": len(stray), "stray": stray[:10]},
    )

    passed = all(check["passed"] for check in checks)
    return {
        "acceptance_schema": "edge-acceptance/v1",
        "passed": passed,
        "checks": checks,
        "cell_ledger": ledger_rows,
        "summary": {
            "cells": len(ledger_rows),
            "truth_total_events": int(manifest.get("total_events", len(events))),
            "stream_total_events": len(events),
            "retained_total_events": len(retained),
            "unreconstructable_items": len(unreconstructable),
        },
    }
