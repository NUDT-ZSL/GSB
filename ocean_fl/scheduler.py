"""阶段 3：预算约束下的参与集合与上报窗口编排。

编排策略（确定性、可解释）：
  1. 阶段 2 判定不可行的候选直接排除，依据 infeasible（附不可行原因）；
  2. 可行候选按“截止风险优先 + 历史公平性 + 长传输优先”排序：
       首要键 slack = agg_close - 最早预计完成（越小越危险，先编排）；
       次键站点历史纳入比例（越低越优先，避免偏远站被系统性挤出）；
       再次键传输时长（越长越先），最后按站点编号稳定排序；
  3. 依次贪心分配：先落窗口（错峰起点 + 预计时长），窗口不得越过在线终点，
     再检查剩余预算；任一不满足即记录对应排除依据并释放本轮候选；
  4. 预算不足时不中断扫描，后续更小的候选仍可填入剩余预算。

硬不变量：allocated_bytes <= budget_bytes。
"""

from __future__ import annotations

from . import config as C
from .model import (
    Allocation,
    Estimate,
    PlanExclusion,
    RoundConfig,
    SchedulePlan,
    StationProfile,
)


def _priority_key(estimate: Estimate, hist_ratio: float, agg_close: float) -> tuple[float, float, float, str]:
    slack = agg_close - estimate.earliest_complete_s
    return (round(slack, 3), round(hist_ratio, 6), -round(estimate.transfer_seconds, 3), estimate.station_id)


def schedule_round(
    round_cfg: RoundConfig,
    stations_by_id: dict[str, StationProfile],
    estimates: dict[str, Estimate],
    history_ratio: dict[str, float] | None = None,
) -> SchedulePlan:
    history_ratio = history_ratio or {}
    budget = int(round_cfg.budget_bytes)
    close = round_cfg.agg_close_offset_s
    decision_log: list[dict] = []
    allocations: list[Allocation] = []
    exclusions: list[PlanExclusion] = []

    feasible_items: list[tuple[tuple, Estimate]] = []
    for sid in round_cfg.candidate_ids:
        estimate = estimates[sid]
        station = stations_by_id[sid]
        if not estimate.feasible:
            detail = "；".join(estimate.infeasible_reasons)
            exclusions.append(
                PlanExclusion(
                    station_id=sid,
                    reason_code=C.PLAN_REASON_INFEASIBLE,
                    reason_detail=f"本轮不可行：{detail}",
                    required_bytes=estimate.budget_occupy_bytes,
                    budget_remaining_at_decision=None,
                    estimate=estimate,
                )
            )
            decision_log.append({
                "station_id": sid, "decision": "excluded",
                "reason": C.PLAN_REASON_INFEASIBLE, "detail": detail,
                "required_bytes": estimate.budget_occupy_bytes,
            })
            continue
        hist = float(history_ratio.get(sid, station.prior_inclusion_ratio))
        key = _priority_key(estimate, hist, close)
        feasible_items.append((key, estimate))

    feasible_items.sort(key=lambda item: item[0])
    remaining = budget

    for key, estimate in feasible_items:
        sid = estimate.station_id
        station = stations_by_id[sid]
        order = len(allocations)
        assigned_start = max(
            station.window_start_offset_s,
            C.PLAN_DISPATCH_BASE_S + order * C.WINDOW_STAGGER_S,
        )
        assigned_end = round(assigned_start + estimate.transfer_seconds, 2)
        required = estimate.budget_occupy_bytes

        if assigned_end > station.window_end_offset_s + 1e-9:
            detail = (
                f"分配窗口 [{assigned_start:.1f},{assigned_end:.1f}] 越过在线窗口终点 "
                f"{station.window_end_offset_s:.1f}（传输 {estimate.transfer_seconds:.1f}s）"
            )
            exclusions.append(PlanExclusion(
                station_id=sid, reason_code=C.PLAN_REASON_WINDOW, reason_detail=detail,
                required_bytes=required, budget_remaining_at_decision=remaining, estimate=estimate,
            ))
            decision_log.append({
                "station_id": sid, "decision": "excluded", "reason": C.PLAN_REASON_WINDOW,
                "detail": detail, "required_bytes": required, "budget_remaining": remaining,
                "assigned_start_s": assigned_start, "assigned_end_s": assigned_end,
            })
            continue

        if required > remaining + 1e-9:
            detail = f"需占用 {required} 字节，剩余预算 {remaining} 字节"
            exclusions.append(PlanExclusion(
                station_id=sid, reason_code=C.PLAN_REASON_BUDGET, reason_detail=detail,
                required_bytes=required, budget_remaining_at_decision=remaining, estimate=estimate,
            ))
            decision_log.append({
                "station_id": sid, "decision": "excluded", "reason": C.PLAN_REASON_BUDGET,
                "detail": detail, "required_bytes": required, "budget_remaining": remaining,
            })
            continue

        allocation = Allocation(
            station_id=sid,
            order=order,
            assigned_start_s=round(assigned_start, 2),
            assigned_end_s=assigned_end,
            estimated_complete_s=estimate.earliest_complete_s,
            allocated_bytes=required,
            priority_score=(key[0], key[1], key[2]),
        )
        allocations.append(allocation)
        remaining -= required
        decision_log.append({
            "station_id": sid, "decision": "selected", "order": order,
            "assigned_start_s": allocation.assigned_start_s,
            "assigned_end_s": allocation.assigned_end_s,
            "estimated_complete_s": estimate.earliest_complete_s,
            "allocated_bytes": required, "budget_remaining_after": remaining,
            "priority_slack_s": key[0], "hist_ratio": key[1],
        })

    allocated = budget - remaining
    if allocated > budget:
        raise RuntimeError(f"预算守恒破坏：allocated={allocated} > budget={budget}")
    return SchedulePlan(
        round_idx=round_cfg.round_idx,
        allocations=allocations,
        exclusions=exclusions,
        allocated_bytes=int(allocated),
        budget_bytes=budget,
        decision_log=decision_log,
    )
