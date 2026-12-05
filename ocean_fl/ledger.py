"""阶段 6：逐轮预算账目、参与账目与对账守恒。

预算口径（在报告与数据库中保持一致）：
  budget_quota_bytes      本轮上传预算额度 B
  allocated_bytes         调度器为入选站点预留的更新大小合计 A（硬约束 A ≤ B）
  actual_occupied_bytes   入选站点中“已到达且载荷有效”的事件实际字节合计 O

分配-实际差额 D = A - O 被逐项归因到：
  transport_loss_bytes    入选但传输丢失（预留额度未形成中心入账占用）
  payload_missing_bytes   入选但载荷缺失/无效（计划大小未兑现为有效载荷）
  size_delta_bytes        有效到达事件实际大小与分配大小之差（本确定性样本为 0）
  unreconciled_bytes      以上归因无法解释的残差，非 0 即对账不平项
恒等式：A = O + transport_loss + payload_missing + size_delta + unreconciled。
"""

from __future__ import annotations

from . import config as C
from .adjudication import AdjudicationSummary
from .model import AggregateResult, RoundConfig, SchedulePlan, StationRoundRow


def build_round_ledger(
    round_cfg: RoundConfig,
    plan: SchedulePlan,
    rows: list[StationRoundRow],
    close_aggregate: AggregateResult,
    final_aggregate: AggregateResult,
    summary: AdjudicationSummary,
) -> dict:
    candidate_rows = [r for r in rows if r.candidate]
    selected_rows = [r for r in candidate_rows if r.selected]

    actual_occupied = 0
    transport_loss_bytes = 0
    payload_missing_bytes = 0
    size_delta_bytes = 0
    wire_received_bytes = 0

    for row in selected_rows:
        allocated = int(row.allocated_bytes)
        event = row.event
        if event is not None and not event.lost:
            wire_received_bytes += int(event.size_bytes)
        if event is not None and event.lost:
            transport_loss_bytes += allocated
            continue
        if event is None or not event.payload_valid:
            payload_missing_bytes += allocated
            continue
        actual_size = int(event.size_bytes)
        actual_occupied += actual_size
        size_delta_bytes += allocated - actual_size

    allocated = int(plan.allocated_bytes)
    budget_quota = int(plan.budget_bytes)
    difference = allocated - actual_occupied
    attributed = transport_loss_bytes + payload_missing_bytes + size_delta_bytes
    unreconciled = difference - attributed

    included_count = sum(1 for r in candidate_rows if r.included)
    not_included_count = len(candidate_rows) - included_count
    plan_excluded_count = len(plan.exclusions)

    disposition_counts = summary.disposition_counts
    included_by_disposition = (
        disposition_counts.get(C.DISP_ON_TIME, 0)
        + disposition_counts.get(C.DISP_ADMITTED_LATE, 0)
    )
    all_disposition_total = sum(disposition_counts.values())

    budget_constraint_ok = allocated <= budget_quota
    plan_conservation_ok = len(candidate_rows) == len(selected_rows) + plan_excluded_count
    disposition_conservation_ok = (
        all_disposition_total == len(candidate_rows)
        and included_by_disposition == included_count
    )
    reconciliation_ok = unreconciled == 0
    conservation_ok = (
        budget_constraint_ok and plan_conservation_ok
        and disposition_conservation_ok and reconciliation_ok
    )

    attribution_breakdown = {
        C.DISP_BUDGET_REJECTED: summary.attribution_counts.get(C.DISP_BUDGET_REJECTED, 0),
        C.DISP_LATE_BEYOND: summary.attribution_counts.get(C.DISP_LATE_BEYOND, 0),
        C.DISP_PAYLOAD_MISSING: summary.attribution_counts.get(C.DISP_PAYLOAD_MISSING, 0),
        C.DISP_WINDOW_SETTLED: summary.attribution_counts.get(C.DISP_WINDOW_SETTLED, 0),
    }

    return {
        "round_idx": round_cfg.round_idx,
        "budget_quota_bytes": budget_quota,
        "allocated_bytes": allocated,
        "actual_occupied_bytes": actual_occupied,
        "budget_headroom_bytes": budget_quota - allocated,
        "budget_utilization": round(allocated / budget_quota, 6) if budget_quota else 0.0,
        "candidate_count": len(candidate_rows),
        "participant_count": len(selected_rows),
        "plan_excluded_count": plan_excluded_count,
        "included_update_count": included_count,
        "not_included_count": not_included_count,
        "included_by_disposition": {
            C.DISP_ON_TIME: disposition_counts.get(C.DISP_ON_TIME, 0),
            C.DISP_ADMITTED_LATE: disposition_counts.get(C.DISP_ADMITTED_LATE, 0),
        },
        "attribution_counts": attribution_breakdown,
        "disposition_counts": disposition_counts,
        "adjudication_rates": summary.to_dict(),
        "budget_reconciliation": {
            "allocated_minus_actual_bytes": difference,
            "transport_loss_bytes": transport_loss_bytes,
            "payload_missing_bytes": payload_missing_bytes,
            "size_realization_delta_bytes": size_delta_bytes,
            "attributed_difference_bytes": attributed,
            "unreconciled_bytes": unreconciled,
            "unreconciled_items": (
                [] if unreconciled == 0 else [
                    {"round_idx": round_cfg.round_idx, "unreconciled_bytes": unreconciled,
                    "note": "分配额度与实际占用差额无法归因，列为对账不平项"}
                ]
            ),
            "reconciliation_ok": reconciliation_ok,
            "wire_received_bytes": wire_received_bytes,
        },
        "conservation_checks": {
            "budget_constraint_ok": budget_constraint_ok,
            "plan_conservation_ok": plan_conservation_ok,
            "disposition_conservation_ok": disposition_conservation_ok,
            "reconciliation_ok": reconciliation_ok,
            "conservation_ok": conservation_ok,
        },
        "close_aggregate": _agg_dict(close_aggregate),
        "final_aggregate": _agg_dict(final_aggregate),
    }


def _agg_dict(agg: AggregateResult) -> dict:
    return {
        "stage": agg.stage,
        "empty": agg.empty,
        "empty_reason": agg.empty_reason,
        "total_weight": agg.total_weight,
        "contributing_station_ids": list(agg.contributing_station_ids),
        "vector": agg.vector,
    }
