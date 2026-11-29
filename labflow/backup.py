"""备用网关承接上界指派与承接结果汇总。"""

from __future__ import annotations

from .model import LossReason, Policy


ASSIGNED = "ASSIGNED"
REJECTED_RATE = "REJECTED_RATE_BOUND"
REJECTED_BUFFER = "REJECTED_BUFFER_OVERFLOW"


def _window_demand(scenario, instrument, start, end):
    series = scenario.offered.get(instrument.instrument_id, [0] * scenario.horizon)
    return [series[slot] if start <= slot <= end else 0 for slot in range(scenario.horizon)]


def assign_takeover(scenario, policy: Policy):
    """按承接速率上界做确定性贪心指派。

    仪器按重要度降序、窗口内需求总量降序、仪器标识升序排序；
    备用网关按标识升序逐个尝试，同一仪器全局只指派一次。
    """
    backups = sorted((gw for gw in scenario.gateways.values() if gw.is_backup),
                     key=lambda gw: gw.gateway_id)
    limits = {gw.gateway_id: policy.gateway_param(gw.gateway_id, "takeover_rate",
                                                  gw.takeover_rate)
              for gw in backups}
    committed = {gw.gateway_id: [0] * scenario.horizon for gw in backups}
    assignments: dict = {}
    event_reports = []

    for event in scenario.events:
        primary_id = event.gateway_id
        members = scenario.instruments_of(primary_id)
        members.sort(key=lambda inst: (-inst.importance,
                                       -sum(_window_demand(scenario, inst,
                                                           event.start_slot, event.end_slot)),
                                       inst.instrument_id))
        instrument_rows = []
        for inst in members:
            demand = _window_demand(scenario, inst, event.start_slot, event.end_slot)
            if inst.instrument_id in assignments:
                instrument_rows.append({
                    "instrument_id": inst.instrument_id,
                    "status": ASSIGNED,
                    "target_gateway_id": assignments[inst.instrument_id],
                    "over_limit_slot": None,
                    "reason": "ALREADY_ASSIGNED",
                })
                continue
            target = None
            for backup in backups:
                bgid = backup.gateway_id
                limit = limits[bgid]
                if all(committed[bgid][slot] + demand[slot] <= limit
                       for slot in range(scenario.horizon)):
                    target = bgid
                    break
            if target is None:
                over_slot = min(event.start_slot + policy.switch_window,
                                scenario.horizon - 1)
                instrument_rows.append({
                    "instrument_id": inst.instrument_id,
                    "status": REJECTED_RATE,
                    "target_gateway_id": None,
                    "over_limit_slot": over_slot,
                    "reason": "ALL_BACKUP_RATE_BOUNDS_EXCEEDED",
                })
                continue
            assignments[inst.instrument_id] = target
            for slot in range(scenario.horizon):
                committed[target][slot] += demand[slot]
            instrument_rows.append({
                "instrument_id": inst.instrument_id,
                "status": ASSIGNED,
                "target_gateway_id": target,
                "over_limit_slot": None,
                "reason": None,
            })
        event_reports.append({
            "event_id": event.event_id,
            "gateway_id": primary_id,
            "start_slot": event.start_slot,
            "end_slot": event.end_slot,
            "switch_window": policy.switch_window,
            "instruments": instrument_rows,
        })

    return {
        "events": event_reports,
        "assignments": assignments,
        "backup_demand": committed,
        "rate_limits": limits,
    }


def build_takeover_report(scenario, policy, assignment, sim_result):
    """结合队列推演结果补全缓冲占用、积压消解与缓冲溢出标记。"""
    node_accounts = sim_result["node_accounts"]
    first_backup_loss = {}
    for loss in sim_result["losses"]:
        if loss["reason"] != LossReason.BACKUP_OVERFLOW:
            continue
        iid = loss["instrument_id"]
        first_backup_loss[iid] = min(first_backup_loss.get(iid, loss["slot"]), loss["slot"])

    gateway_reports = []
    for backup in sorted((gw for gw in scenario.gateways.values() if gw.is_backup),
                         key=lambda gw: gw.gateway_id):
        bgid = backup.gateway_id
        accounts = node_accounts.get(bgid, [])
        horizon_accounts = [acc for acc in accounts if not acc["drain"]]
        arrivals = [acc["arrival"] for acc in horizon_accounts]
        occupancy = [acc["occupancy"] for acc in horizon_accounts]
        clear_slot = _backlog_clear_slot(accounts)
        gateway_reports.append({
            "gateway_id": bgid,
            "takeover_rate_bound": assignment["rate_limits"][bgid],
            "arrival_rate_series": arrivals,
            "occupancy_series": occupancy,
            "peak_arrival_rate": max(arrivals, default=0),
            "peak_occupancy": max(occupancy, default=0),
            "backlog_clear_slot": clear_slot,
            "within_rate_bound": all(
                arrivals[slot] <= assignment["rate_limits"][bgid]
                for slot in range(len(arrivals))
            ),
        })

    instrument_rows = []
    for event_report in assignment["events"]:
        for row in event_report["instruments"]:
            merged = dict(row)
            if row["status"] == ASSIGNED and row["instrument_id"] in first_backup_loss:
                merged["status"] = REJECTED_BUFFER
                merged["over_limit_slot"] = first_backup_loss[row["instrument_id"]]
                merged["reason"] = "BACKUP_BUFFER_OVERFLOW"
            instrument_rows.append(merged)

    return {
        "gateway_reports": gateway_reports,
        "instruments": instrument_rows,
        "events": assignment["events"],
        "assignments": assignment["assignments"],
    }


def _backlog_clear_slot(accounts):
    """最后一次出现积压后，第一个持续清空的时隙；未消解返回 None。"""
    backlog_slots = [acc["slot"] for acc in accounts if acc["backlog"]]
    if not backlog_slots:
        return accounts[0]["slot"] if accounts else None
    last_backlog = max(backlog_slots)
    for acc in accounts:
        if acc["slot"] > last_backlog and acc["occupancy"] == 0:
            return acc["slot"]
    return None

