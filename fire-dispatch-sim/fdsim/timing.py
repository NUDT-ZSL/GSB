"""逐警情分段耗时核算、达标判定、停滞段定位与时间占比账目。"""

from .loader import SEGMENT_BOUNDS, SEGMENTS


def incident_timing(flow, time_limits):
    """单警情的整数逻辑时刻差核算，供全量与增量重算共用。"""
    times = flow["times"]
    segments = {
        seg: times[end] - times[start]
        for seg, (start, end) in SEGMENT_BOUNDS.items()
    }
    total = times["t_feedback_est"] - times["t_receive"]
    limit = time_limits[flow["level"]]
    overtime = max(0, total - limit)
    return {
        "incident_id": flow["id"],
        "level": flow["level"],
        "district": flow["district"],
        "segments": segments,
        "total": total,
        "limit": limit,
        "status": "overtime" if overtime > 0 else "on_time",
        "overtime_seconds": overtime,
    }


def compute_timing(valid_flows, time_limits):
    """逐警情时效核算 + 各等级达标率汇总。"""
    records = [
        incident_timing(flow, time_limits)
        for flow in sorted(valid_flows.values(), key=lambda f: f["id"])
    ]
    levels = {}
    for rec in records:
        bucket = levels.setdefault(
            rec["level"], {"total": 0, "on_time": 0, "overtime": 0}
        )
        bucket["total"] += 1
        bucket["on_time" if rec["status"] == "on_time" else "overtime"] += 1
    level_summary = {
        level: {
            "total": b["total"],
            "on_time": b["on_time"],
            "overtime": b["overtime"],
            "on_time_rate": round(b["on_time"] / b["total"], 6) if b["total"] else None,
        }
        for level, b in sorted(levels.items())
    }
    overall_total = len(records)
    overall_on_time = sum(1 for r in records if r["status"] == "on_time")
    return {
        "records": records,
        "level_summary": level_summary,
        "overall": {
            "total": overall_total,
            "on_time": overall_on_time,
            "overtime": overall_total - overall_on_time,
            "on_time_rate": round(overall_on_time / overall_total, 6)
            if overall_total
            else None,
        },
    }


def locate_stagnation(record, topology):
    """停滞段：耗时最长且超过该段容量参考值；并列取距受理台更近的段。"""
    best = None
    for idx, seg in enumerate(SEGMENTS):
        duration = record["segments"][seg]
        cap_ref = topology["segments"][seg]["capacity_ref"]
        if duration <= cap_ref:
            continue
        if best is None or duration > best[1]:
            best = (seg, duration, idx)
    if best is None:
        return None
    return {
        "segment": best[0],
        "duration": best[1],
        "capacity_ref": topology["segments"][best[0]]["capacity_ref"],
    }


def overtime_account(records):
    """时间占比账目：各段超标警情消耗总时长 / 所有超标警情总时长。"""
    overtime_records = [r for r in records if r["status"] == "overtime"]
    total_overtime = sum(r["total"] for r in overtime_records)
    account = {}
    for seg in SEGMENTS:
        seg_seconds = sum(r["segments"][seg] for r in overtime_records)
        account[seg] = {
            "seconds": seg_seconds,
            "share": round(seg_seconds / total_overtime, 6)
            if total_overtime
            else 0.0,
        }
    return {
        "overtime_incidents": len(overtime_records),
        "overtime_total_seconds": total_overtime,
        "segments": account,
    }


def stagnation_report(records, topology):
    """逐超标警情停滞段定位。"""
    report = []
    for rec in records:
        if rec["status"] != "overtime":
            continue
        report.append(
            {
                "incident_id": rec["incident_id"],
                "stagnation_segment": locate_stagnation(rec, topology),
            }
        )
    return report
