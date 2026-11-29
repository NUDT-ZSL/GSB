"""维护/故障解除后的缺口补传结算。"""

from __future__ import annotations

from .model import LossReason, RetransmitCode


def settle_retransmission(scenario, policy, sim_result, gap_report, assignment):
    feasible = []
    infeasible = []
    horizon = scenario.horizon
    accounts = sim_result["node_accounts"]

    for event in scenario.events:
        recovery_slot = event.end_slot + 1
        primary_id = event.gateway_id
        members = {inst.instrument_id for inst in scenario.instruments_of(primary_id)}
        event_intervals = [
            interval for interval in gap_report["intervals"]
            if interval["instrument_id"] in members
            and interval["primary_reason"] == LossReason.SWITCH_GAP
            and interval["event_id"] == event.event_id
        ]
        for interval in event_intervals:
            iid = interval["instrument_id"]
            age_at_recovery = recovery_slot - interval["end_slot"]
            base_row = {
                "instrument_id": iid,
                "event_id": event.event_id,
                "start_slot": interval["start_slot"],
                "end_slot": interval["end_slot"],
                "missing_messages": interval["missing_messages"],
                "recovery_slot": recovery_slot if recovery_slot < horizon else None,
                "age_at_recovery": age_at_recovery,
                "retransmit_window": policy.retransmit_window,
            }
            if age_at_recovery > policy.retransmit_window:
                infeasible.append({**base_row, "code": RetransmitCode.WINDOW_EXPIRED,
                                   "target_gateway_id": None,
                                   "reason": "缺口最末时隙早于恢复时刻的可补传时间窗"})
                continue
            target, margin = _find_margin(accounts, primary_id, assignment, iid,
                                          recovery_slot, horizon,
                                          interval["missing_messages"])
            if target is None:
                infeasible.append({**base_row, "code": RetransmitCode.NO_CAPACITY_MARGIN,
                                   "target_gateway_id": None,
                                   "reason": f"恢复时刻可用余量 {margin} 小于缺口报文数"})
            else:
                feasible.append({**base_row, "code": RetransmitCode.OK,
                                 "target_gateway_id": target,
                                 "available_margin": margin,
                                 "reason": "在补传时间窗内且目标网关具备足够余量"})

    return {"feasible": feasible, "infeasible": infeasible,
            "feasible_messages": sum(row["missing_messages"] for row in feasible),
            "infeasible_messages": sum(row["missing_messages"] for row in infeasible)}


def _find_margin(accounts, primary_id, assignment, instrument_id, recovery_slot,
                 horizon, required):
    if recovery_slot < horizon:
        primary_accounts = accounts.get(primary_id, [])
        primary = next((acc for acc in primary_accounts
                        if acc["slot"] == recovery_slot and not acc["drain"]), None)
        if primary is not None:
            margin = primary["effective_rate"] - primary["arrival"]
            if margin >= required:
                return primary_id, margin
    backup_id = assignment["assignments"].get(instrument_id)
    if backup_id is not None and recovery_slot < horizon:
        backup = next((acc for acc in accounts.get(backup_id, [])
                       if acc["slot"] == recovery_slot and not acc["drain"]), None)
        if backup is not None:
            margin = backup["effective_rate"] - backup["arrival"]
            if margin >= required:
                return backup_id, margin
    return None, 0

