"""阶段 8：独立加权聚合核算与浮标级纳入比例统计。

该模块不调用 aggregation.py 的 NumPy 内核，而是用标准库 math.fsum 独立
重算每轮“裁决后有效更新集合”的加权平均作为基准，逐轮比对：
  * 内核最终聚合向量 vs 独立基准（权重归一/数值一致性）；
  * 窗口关闭时内核向量 vs 独立基准（量化窗口裁剪与容错纳入带来的预期偏差）；
  * 参与账目/预算账目字段 vs 从逐站点行重算结果。
超容差时给出偏差来源（window_clipping / fault_tolerance_inclusion /
weight_normalization）与证据。
"""

from __future__ import annotations

import math
from typing import Any

from . import config as C


def independent_weighted_aggregate(
    updates: list[tuple[str, list[float], int]],
) -> dict[str, Any]:
    """纯标准库实现的加权平均，返回与内核同构的结果字典。"""
    usable = [(sid, vec, int(w)) for sid, vec, w in updates if vec is not None]
    total_weight = sum(w for _, _, w in usable)
    if not usable:
        return {"empty": True, "empty_reason": "no_effective_updates",
                "total_weight": 0, "contributing_station_ids": [], "vector": None}
    if total_weight <= 0:
        return {"empty": True, "empty_reason": "zero_total_weight",
                "total_weight": total_weight,
                "contributing_station_ids": [sid for sid, _, _ in usable],
                "vector": None}
    dim = len(usable[0][1])
    vector: list[float] = []
    for dim_idx in range(dim):
        weighted_sum = math.fsum(w * float(vec[dim_idx]) for _, vec, w in usable)
        vector.append(weighted_sum / total_weight)
    return {
        "empty": False, "empty_reason": None, "total_weight": total_weight,
        "contributing_station_ids": [sid for sid, _, _ in usable],
        "vector": vector,
    }


def _max_errors(a: list[float], b: list[float]) -> tuple[float, float]:
    max_abs = 0.0
    max_rel = 0.0
    for x, y in zip(a, b):
        abs_err = abs(x - y)
        max_abs = max(max_abs, abs_err)
        scale = max(abs(x), abs(y), 1e-12)
        max_rel = max(max_rel, abs_err / scale)
    return max_abs, max_rel


def _norm(vector: list[float]) -> float:
    return math.sqrt(math.fsum(x * x for x in vector))


def _row_updates(rows: list[dict], predicate) -> list[tuple[str, list[float], int]]:
    updates = []
    for row in rows:
        if predicate(row) and row.get("vector") is not None:
            event = row.get("event") or {}
            weight = event.get("sample_weight", 0)
            updates.append((row["station_id"], row["vector"], int(weight)))
    return updates


def verify_round(record: dict[str, Any]) -> dict[str, Any]:
    round_idx = record["round_idx"]
    rows = record.get("rows", [])
    ledger = record.get("ledger", {})
    kernel_final = record.get("final_aggregate", {})
    kernel_close = record.get("close_aggregate", {})

    effective_updates = _row_updates(rows, lambda r: bool(r.get("included")))
    close_updates = _row_updates(
        rows, lambda r: r.get("disposition") == C.DISP_ON_TIME
    )
    baseline_final = independent_weighted_aggregate(effective_updates)
    baseline_close = independent_weighted_aggregate(close_updates)

    anomalies: list[str] = []
    vector_checks: dict[str, Any] = {}

    # 1) 内核最终向量 vs 独立基准（同一裁决后集合，必须在容差内）
    if kernel_final.get("empty") or baseline_final["empty"]:
        empty_match = bool(kernel_final.get("empty")) == bool(baseline_final["empty"])
        reason_match = kernel_final.get("empty_reason") == baseline_final["empty_reason"]
        vector_checks["final_empty_match"] = empty_match and reason_match
        if not (empty_match and reason_match):
            anomalies.append(
                f"R{round_idx}: 空聚合标记不一致 kernel={kernel_final.get('empty_reason')} "
                f"baseline={baseline_final['empty_reason']}"
            )
        final_max_abs = final_max_rel = 0.0
    else:
        final_max_abs, final_max_rel = _max_errors(kernel_final["vector"], baseline_final["vector"])
        within = final_max_abs <= C.AGG_ATOL or final_max_rel <= C.AGG_RTOL
        vector_checks["kernel_vs_baseline"] = {
            "max_abs_err": final_max_abs, "max_rel_err": final_max_rel,
            "tolerance_atol": C.AGG_ATOL, "tolerance_rtol": C.AGG_RTOL,
            "within_tolerance": within,
        }
        if not within:
            anomalies.append(
                f"R{round_idx}: 内核最终向量与独立核算超容差 "
                f"abs={final_max_abs:.3e} rel={final_max_rel:.3e}，"
                "疑似权重归一/内核实现偏差（weight_normalization）"
            )

    # 2) 窗口关闭内核 vs 独立关闭基准（同集合同样应一致）
    if kernel_close.get("empty") or baseline_close["empty"]:
        close_match = bool(kernel_close.get("empty")) == bool(baseline_close["empty"])
        vector_checks["close_empty_match"] = close_match
        if not close_match:
            anomalies.append(f"R{round_idx}: 窗口关闭聚合空标记不一致")
        close_max_abs = close_max_rel = 0.0
    else:
        close_max_abs, close_max_rel = _max_errors(kernel_close["vector"], baseline_close["vector"])
        within_close = close_max_abs <= C.AGG_ATOL or close_max_rel <= C.AGG_RTOL
        vector_checks["close_kernel_vs_baseline"] = {
            "max_abs_err": close_max_abs, "max_rel_err": close_max_rel,
            "within_tolerance": within_close,
        }
        if not within_close:
            anomalies.append(f"R{round_idx}: 窗口关闭内核与独立核算超容差")

    # 3) 预期内的窗口裁剪 / 容错纳入偏差来源量化
    admitted_rows = [r for r in rows if r.get("disposition") == C.DISP_ADMITTED_LATE]
    clipped_rows = [
        r for r in rows
        if r.get("event") and not r["event"].get("lost") and r["event"].get("payload_valid")
        and (r["event"].get("event_complete_s", 0) > C.AGG_CLOSE_OFFSET_S)
    ]
    admitted_weight = sum(int((r.get("event") or {}).get("sample_weight", 0)) for r in admitted_rows)
    clipped_weight = sum(int((r.get("event") or {}).get("sample_weight", 0)) for r in clipped_rows)

    delta_norm = None
    close_vs_final_err = None
    if not kernel_close.get("empty") and not baseline_final["empty"]:
        delta_vec = [
            baseline_final["vector"][i] - kernel_close["vector"][i]
            for i in range(len(baseline_final["vector"]))
        ]
        delta_norm = _norm(delta_vec)
        close_vs_final_err = {
            "delta_norm_close_to_final": delta_norm,
            "note": "该差异由窗口关闭后到达更新造成，属预期偏差",
        }

    deviation_sources = [
        {
            "source": "window_clipping",
            "label": "窗口裁剪",
            "affected_station_ids": [r["station_id"] for r in clipped_rows],
            "clipped_update_count": len(clipped_rows),
            "clipped_sample_weight": clipped_weight,
            "magnitude": float(len(clipped_rows)),
        },
        {
            "source": "fault_tolerance_inclusion",
            "label": "容错纳入",
            "affected_station_ids": [r["station_id"] for r in admitted_rows],
            "admitted_update_count": len(admitted_rows),
            "admitted_sample_weight": admitted_weight,
            "vector_delta_norm": delta_norm,
            "magnitude": float(admitted_weight),
        },
        {
            "source": "weight_normalization",
            "label": "权重归一",
            "kernel_vs_independent_max_abs_err": final_max_abs,
            "kernel_vs_independent_max_rel_err": final_max_rel,
            "magnitude": final_max_abs,
        },
    ]

    # 4) 参与账目 / 预算账目重算比对
    ledger_checks = _check_ledger(rows, ledger)
    if not ledger_checks["all_match"]:
        anomalies.extend(ledger_checks["mismatches"])

    return {
        "round_idx": round_idx,
        "ok": not anomalies,
        "anomalies": anomalies,
        "vector_checks": vector_checks,
        "close_vs_final": close_vs_final_err,
        "deviation_sources": deviation_sources,
        "ledger_checks": ledger_checks,
        "baseline_final": {
            "empty": baseline_final["empty"],
            "total_weight": baseline_final["total_weight"],
            "contributing_station_ids": baseline_final["contributing_station_ids"],
            "vector": baseline_final["vector"],
        },
    }


def _check_ledger(rows: list[dict], ledger: dict[str, Any]) -> dict[str, Any]:
    candidate_rows = [r for r in rows if r.get("candidate")]
    selected = [r for r in candidate_rows if r.get("selected")]
    included = [r for r in candidate_rows if r.get("included")]
    allocated = sum(int(r.get("allocated_bytes") or 0) for r in selected)
    actual = 0
    loss_bytes = payload_bytes = size_delta = 0
    for row in selected:
        alloc = int(row.get("allocated_bytes") or 0)
        event = row.get("event") or {}
        if event.get("lost"):
            loss_bytes += alloc
        elif not event.get("payload_valid"):
            payload_bytes += alloc
        else:
            actual += int(event.get("size_bytes") or 0)
            size_delta += alloc - int(event.get("size_bytes") or 0)
    unreconciled = allocated - actual - loss_bytes - payload_bytes - size_delta

    mismatches: list[str] = []
    comparisons = {
        "candidate_count": (ledger.get("candidate_count"), len(candidate_rows)),
        "participant_count": (ledger.get("participant_count"), len(selected)),
        "included_update_count": (ledger.get("included_update_count"), len(included)),
        "allocated_bytes": (ledger.get("allocated_bytes"), allocated),
        "actual_occupied_bytes": (ledger.get("actual_occupied_bytes"), actual),
    }
    for name, (reported, recomputed) in comparisons.items():
        if reported != recomputed:
            mismatches.append(
                f"账目字段 {name} 不一致：ledger={reported} 重算={recomputed}"
            )
    recon = ledger.get("budget_reconciliation", {})
    if recon.get("unreconciled_bytes", 0) != unreconciled:
        mismatches.append(
            f"对账残差不一致：ledger={recon.get('unreconciled_bytes')} 重算={unreconciled}"
        )
    if ledger.get("allocated_bytes", 0) > ledger.get("budget_quota_bytes", 0):
        mismatches.append("分配额度超过预算额度")

    return {
        "all_match": not mismatches,
        "mismatches": mismatches,
        "recomputed": {
            "candidate_count": len(candidate_rows),
            "participant_count": len(selected),
            "included_update_count": len(included),
            "allocated_bytes": allocated,
            "actual_occupied_bytes": actual,
            "transport_loss_bytes": loss_bytes,
            "payload_missing_bytes": payload_bytes,
            "size_delta_bytes": size_delta,
            "unreconciled_bytes": unreconciled,
        },
    }


def station_inclusion_stats(records: list[dict], stations: list[dict]) -> list[dict[str, Any]]:
    """浮标级纳入比例：供协调员复核偏远站点是否被系统性排除。"""
    tier_of = {s["station_id"]: s.get("tier", "unknown") for s in stations}
    label_of = {s["station_id"]: s.get("tier_label", tier_of.get(s["station_id"], "")) for s in stations}
    stats: dict[str, dict[str, Any]] = {
        sid: {
            "station_id": sid, "tier": tier_of.get(sid, "unknown"),
            "tier_label": label_of.get(sid, ""),
            "candidate_rounds": 0, "selected_rounds": 0, "included_rounds": 0,
            "on_time_rounds": 0, "admitted_late_rounds": 0,
            "budget_rejected_rounds": 0, "late_beyond_rounds": 0,
            "payload_missing_rounds": 0, "window_settled_rounds": 0,
            "allocated_bytes_total": 0,
        }
        for sid in tier_of
    }
    for record in records:
        for row in record.get("rows", []):
            sid = row["station_id"]
            if sid not in stats or not row.get("candidate"):
                continue
            st = stats[sid]
            st["candidate_rounds"] += 1
            if row.get("selected"):
                st["selected_rounds"] += 1
                st["allocated_bytes_total"] += int(row.get("allocated_bytes") or 0)
            disposition = row.get("disposition")
            if row.get("included"):
                st["included_rounds"] += 1
            if disposition == C.DISP_ON_TIME:
                st["on_time_rounds"] += 1
            elif disposition == C.DISP_ADMITTED_LATE:
                st["admitted_late_rounds"] += 1
            elif disposition == C.DISP_BUDGET_REJECTED:
                st["budget_rejected_rounds"] += 1
            elif disposition == C.DISP_LATE_BEYOND:
                st["late_beyond_rounds"] += 1
            elif disposition == C.DISP_PAYLOAD_MISSING:
                st["payload_missing_rounds"] += 1
            elif disposition == C.DISP_WINDOW_SETTLED:
                st["window_settled_rounds"] += 1

    result = []
    for sid, st in stats.items():
        cand = st["candidate_rounds"]
        st["inclusion_ratio"] = round(st["included_rounds"] / cand, 6) if cand else 0.0
        st["authorization_ratio"] = round(st["selected_rounds"] / cand, 6) if cand else 0.0
        result.append(st)
    result.sort(key=lambda s: (s["inclusion_ratio"], s["station_id"]))
    return result


def tier_inclusion_summary(station_stats: list[dict]) -> list[dict[str, Any]]:
    tiers: dict[str, list[dict]] = {}
    for st in station_stats:
        tiers.setdefault(st["tier"], []).append(st)
    summary = []
    for tier, items in tiers.items():
        total_cand = sum(i["candidate_rounds"] for i in items)
        total_inc = sum(i["included_rounds"] for i in items)
        summary.append({
            "tier": tier,
            "tier_label": items[0]["tier_label"],
            "station_count": len(items),
            "candidate_rounds": total_cand,
            "included_rounds": total_inc,
            "avg_inclusion_ratio": round(total_inc / total_cand, 6) if total_cand else 0.0,
            "min_station_inclusion_ratio": min(i["inclusion_ratio"] for i in items),
            "max_station_inclusion_ratio": max(i["inclusion_ratio"] for i in items),
        })
    order = {"nearshore": 0, "midshore": 1, "remote": 2}
    summary.sort(key=lambda t: order.get(t["tier"], 9))
    return summary


def verify_all(records: list[dict], stations: list[dict]) -> dict[str, Any]:
    round_checks = [verify_round(r) for r in records]
    station_stats = station_inclusion_stats(records, stations)
    tier_summary = tier_inclusion_summary(station_stats)
    all_ok = all(c["ok"] for c in round_checks)
    total_anomalies = [a for c in round_checks for a in c["anomalies"]]
    max_kernel_err = max(
        (c["vector_checks"].get("kernel_vs_baseline", {}).get("max_abs_err", 0.0)
         for c in round_checks),
        default=0.0,
    )
    return {
        "schema": "ocean-fl-verification/v1",
        "round_count": len(records),
        "all_rounds_verified": all_ok,
        "anomaly_count": len(total_anomalies),
        "anomalies": total_anomalies,
        "max_kernel_vs_independent_abs_err": max_kernel_err,
        "tolerance": {"atol": C.AGG_ATOL, "rtol": C.AGG_RTOL},
        "round_checks": round_checks,
        "station_inclusion_stats": station_stats,
        "tier_inclusion_summary": tier_summary,
    }
