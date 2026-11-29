"""逐仪器缺口区间与缺失报文数清单。"""

from __future__ import annotations

from .model import LossReason


def build_gap_report(scenario, sim_result, assignment):
    horizon = scenario.horizon
    # instrument_id -> slot -> 聚合丢失量
    per_instrument = {iid: [0] * horizon for iid in scenario.instruments}
    slot_reasons = {iid: [set() for _ in range(horizon)]
                    for iid in scenario.instruments}
    event_of_slot = _event_lookup(scenario)

    for loss in sim_result["losses"]:
        iid = loss["instrument_id"]
        per_instrument[iid][loss["slot"]] += loss["qty"]
        slot_reasons[iid][loss["slot"]].add(loss["reason"])

    intervals = []
    for iid in sorted(per_instrument):
        lost_series = per_instrument[iid]
        start = None
        for slot in range(horizon + 1):
            active = slot < horizon and lost_series[slot] > 0
            if active and start is None:
                start = slot
            elif not active and start is not None:
                end = slot - 1
                reasons = set()
                for point in range(start, end + 1):
                    reasons.update(slot_reasons[iid][point])
                missing = sum(lost_series[start:end + 1])
                intervals.append(_interval_row(scenario, iid, start, end, missing,
                                               reasons, event_of_slot, assignment))
                start = None

    instrument_summary = []
    for iid in sorted(per_instrument):
        inst = scenario.instruments[iid]
        total_offered = sim_result["instrument_stats"][iid]["total_offered"]
        total_lost = sum(per_instrument[iid])
        instrument_summary.append({
            "instrument_id": iid,
            "gateway_id": inst.gateway_id,
            "period": inst.period,
            "importance": inst.importance,
            "total_offered": total_offered,
            "total_missing": total_lost,
            "gap_slots": [slot for slot, qty in enumerate(per_instrument[iid]) if qty > 0],
            "complete": total_lost == 0,
        })

    return {
        "intervals": intervals,
        "instrument_summary": instrument_summary,
        "total_missing_messages": sum(row["total_missing"] for row in instrument_summary),
    }


def _event_lookup(scenario):
    lookup = {}
    for event in scenario.events:
        for slot in range(event.start_slot, event.end_slot + 1):
            lookup[(event.gateway_id, slot)] = event
    return lookup


def _interval_row(scenario, iid, start, end, missing, reasons, event_lookup, assignment):
    inst = scenario.instruments[iid]
    event = event_lookup.get((inst.gateway_id, start))
    event_id = event.event_id if event else None
    primary_reason = _primary_reason(reasons)
    expected_reports = _expected_reports(inst.period, start, end)
    target = assignment["assignments"].get(iid)
    return {
        "instrument_id": iid,
        "gateway_id": inst.gateway_id,
        "event_id": event_id,
        "start_slot": start,
        "end_slot": end,
        "duration_slots": end - start + 1,
        "expected_reports": expected_reports,
        "missing_messages": missing,
        "reason_codes": sorted(reasons),
        "primary_reason": primary_reason,
        "target_gateway_id": target,
    }


def _expected_reports(period, start, end):
    return sum(1 for slot in range(start, end + 1) if slot % period == 0)


def _primary_reason(reasons):
    priority = [
        LossReason.SWITCH_GAP,
        LossReason.GATEWAY_OVERFLOW,
        LossReason.BACKUP_OVERFLOW,
        LossReason.AGG_OVERFLOW,
    ]
    for reason in priority:
        if reason in reasons:
            return reason
    return sorted(reasons)[0] if reasons else None

