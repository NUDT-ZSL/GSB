"""增量重算：策略调整后仅重算受影响警情与相关健康窗口，并与全量重算比对。

受影响警情：其总时长区间 [t_receive, t_feedback_est] 与调整生效时间窗有重叠。
相关健康窗口：与生效时间窗重叠的滑动窗口（按步索引）。
"""

from .health import degraded_intervals, overlap_seconds, windowed_values
from .loader import LINKS, SEGMENTS
from .timing import incident_timing


def merged_policy(policy):
    """把 adjustment 中的时效上限与降级系数合并进策略副本。"""
    adjustment = policy.get("adjustment")
    if not adjustment:
        return None
    merged = dict(policy)
    limits = dict(policy["time_limits"])
    limits.update(adjustment.get("time_limits", {}))
    merged["time_limits"] = limits
    if "degrade_factor" in adjustment:
        merged["degrade_factor"] = adjustment["degrade_factor"]
    return merged


def affected_incidents(valid_flows, t0, t1):
    result = []
    for inc_id, flow in sorted(valid_flows.items()):
        start = flow["times"]["t_receive"]
        end = flow["times"]["t_feedback_est"]
        if overlap_seconds(start, end, t0, t1) > 0:
            result.append(flow)
    return result


def incremental_recompute(valid_flows, health, policy):
    """返回增量结果与全量重算的逐警情逐段差异报告；无 adjustment 返回 None。"""
    adjustment = policy.get("adjustment")
    if not adjustment:
        return None
    t0 = adjustment["effective_from"]
    t1 = adjustment["effective_to"]
    new_policy = merged_policy(policy)
    new_limits = new_policy["time_limits"]

    affected = affected_incidents(valid_flows, t0, t1)

    incremental = {flow["id"]: incident_timing(flow, new_limits) for flow in affected}
    full = {
        inc_id: incident_timing(flow, new_limits)
        for inc_id, flow in valid_flows.items()
    }

    consistent = 0
    inconsistent = 0
    differences = []
    for flow in affected:
        inc_id = flow["id"]
        inc_rec = incremental[inc_id]
        full_rec = full[inc_id]
        for seg in SEGMENTS:
            if inc_rec["segments"][seg] == full_rec["segments"][seg]:
                consistent += 1
            else:
                inconsistent += 1
                differences.append(
                    {
                        "incident_id": inc_id,
                        "item": "segment:%s" % seg,
                        "incremental": inc_rec["segments"][seg],
                        "full": full_rec["segments"][seg],
                    }
                )
        for field in ("total", "limit", "status", "overtime_seconds"):
            if inc_rec[field] == full_rec[field]:
                consistent += 1
            else:
                inconsistent += 1
                differences.append(
                    {
                        "incident_id": inc_id,
                        "item": field,
                        "incremental": inc_rec[field],
                        "full": full_rec[field],
                    }
                )

    period = health["period"]
    lo = t0 // period
    hi = min(health["steps"], t1 // period + 1)
    window = policy["health_window"]
    threshold = policy["health_threshold"]
    hw_checked = 0
    hw_consistent = 0
    hw_differences = []
    health_windows = {}
    for link in LINKS:
        series = health["samples"][link]
        inc_values = windowed_values(series, window, lo, hi)
        full_values = windowed_values(series, window)
        inc_intervals = degraded_intervals(series, window, threshold, period, lo, hi)
        entries = []
        for offset, value in enumerate(inc_values):
            step = lo + offset
            full_value = full_values[step]
            hw_checked += 1
            if value == full_value:
                hw_consistent += 1
            else:
                hw_differences.append(
                    {
                        "link": link,
                        "step": step,
                        "incremental": value,
                        "full": full_value,
                    }
                )
            entries.append(
                {"step": step, "windowed": value, "degraded": value < threshold}
            )
        health_windows[link] = {
            "step_range": [lo, hi - 1],
            "windows": entries,
            "degraded_intervals": inc_intervals,
        }

    return {
        "adjustment": adjustment,
        "affected_incidents": [f["id"] for f in affected],
        "incremental_results": {
            inc_id: {
                "segments": rec["segments"],
                "total": rec["total"],
                "limit": rec["limit"],
                "status": rec["status"],
                "overtime_seconds": rec["overtime_seconds"],
            }
            for inc_id, rec in incremental.items()
        },
        "health_windows": health_windows,
        "diff_report": {
            "items_consistent": consistent,
            "items_inconsistent": inconsistent,
            "differences": differences,
            "health_windows_checked": hw_checked,
            "health_windows_consistent": hw_consistent,
            "health_window_differences": hw_differences,
        },
    }
