"""分层依据统计：基线速率、近时段窗口速率、速率突变幅度、错误事件密度。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .constants import EVENT_TYPES

SURGE_INFINITE_SENTINEL = 999.0


def _round(value: float, digits: int = 4) -> float:
    return round(float(value), digits)


def find_peak_cluster(events: list[dict[str, Any]], cluster_sec: int = 120) -> dict[str, Any]:
    """在时间有序事件中用固定宽度滑窗找最密突发簇。

    返回峰值窗口内的事件（供触发事件回查），窗口口径为 ``[ts_i, ts_i+cluster_sec]``。
    """
    if not events:
        return {"cluster_sec": cluster_sec, "count": 0, "start_ts": None, "end_ts": None, "events": []}
    timestamps = [int(e["ts"]) for e in events]
    best_left = 0
    best_right = 0
    best_count = 0
    right = 0
    for left in range(len(events)):
        if right < left:
            right = left
        while right < len(events) and timestamps[right] <= timestamps[left] + cluster_sec:
            right += 1
        count = right - left
        if count > best_count:
            best_count = count
            best_left, best_right = left, right
    cluster_events = [
        {
            "event_id": events[i]["event_id"],
            "ts": events[i]["ts"],
            "error": bool(events[i].get("error", False)),
        }
        for i in range(best_left, best_right)
    ]
    return {
        "cluster_sec": cluster_sec,
        "count": best_count,
        "start_ts": timestamps[best_left],
        "end_ts": timestamps[best_right - 1],
        "events": cluster_events,
    }


def build_cell_stats(
    events: list[dict[str, Any]],
    sites: dict[str, dict[str, Any]],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """统计每个 ``(站点, 事件类型)`` 单元的分层依据。

    返回 ``(cells, cell_events, unknown_site_findings)``：
    - ``cells`` 为可 JSON 序列化的统计字典列表，按站点编号、事件类型字典序稳定排序；
    - ``cell_events`` 保留内存中的时间有序事件列表，供抽样与回查；
    - 事件流中出现登记表未登记站点时产出 E_SITE 线索（由 pipeline 汇总编码）。
    """
    horizon = int(config.get("horizon_sec", 3600))
    window_sec = int(config.get("recent_window_sec", 600))
    base_sec = max(1, horizon - window_sec)
    cluster_sec = int(config.get("layering", {}).get("peak_cluster_sec", 120))

    by_cell: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    unknown_sites: dict[str, int] = defaultdict(int)
    for event in events:
        sid = event.get("site_id", "")
        event_type = event.get("type", "")
        if sid not in sites:
            unknown_sites[sid] += 1
        by_cell[(sid, event_type)].append(event)

    cells: list[dict[str, Any]] = []
    cell_events: dict[str, list[dict[str, Any]]] = {}
    for sid in sorted(sites):
        site = sites[sid]
        registered_by_type = site.get("baseline_rates_per_min", {}) or {}
        for event_type in EVENT_TYPES:
            key = f"{sid}|{event_type}"
            ordered = sorted(
                by_cell.get((sid, event_type), []),
                key=lambda e: (int(e["ts"]), str(e["event_id"])),
            )
            cell_events[key] = ordered
            total = len(ordered)
            errors = sum(1 for e in ordered if e.get("error"))
            window_events = [e for e in ordered if int(e["ts"]) >= horizon - window_sec]
            base_events = [e for e in ordered if int(e["ts"]) < horizon - window_sec]
            win_count = len(window_events)
            base_count = len(base_events)
            win_errors = sum(1 for e in window_events if e.get("error"))

            baseline_rate = base_count / base_sec * 60.0
            window_rate = win_count / window_sec * 60.0
            zero_sample = win_count == 0
            baseline_zero = base_count == 0 and total > 0
            if zero_sample:
                surge_ratio = None
                surge_capped = False
            elif baseline_zero:
                surge_ratio = SURGE_INFINITE_SENTINEL
                surge_capped = True
            else:
                surge_ratio = window_rate / baseline_rate if baseline_rate > 0 else SURGE_INFINITE_SENTINEL
                surge_capped = surge_ratio >= SURGE_INFINITE_SENTINEL

            peak = find_peak_cluster(ordered, cluster_sec=cluster_sec)
            cells.append(
                {
                    "site_id": sid,
                    "type": event_type,
                    "event_count": total,
                    "error_count": errors,
                    "error_density": _round(errors / total) if total else 0.0,
                    "baseline_count": base_count,
                    "window_count": win_count,
                    "window_error_count": win_errors,
                    "window_error_density": _round(win_errors / win_count) if win_count else 0.0,
                    "baseline_duration_sec": base_sec,
                    "window_duration_sec": window_sec,
                    "baseline_rate_per_min": _round(baseline_rate),
                    "window_rate_per_min": _round(window_rate),
                    "registered_baseline_rate_per_min": registered_by_type.get(event_type),
                    "registered_window_rate_per_min_site": site.get(
                        "registered_window_rate_per_min"
                    ),
                    "surge_ratio": _round(surge_ratio, 3) if surge_ratio is not None else None,
                    "surge_capped": surge_capped,
                    "zero_sample": zero_sample,
                    "peak_cluster": peak,
                }
            )

    cells.sort(key=lambda c: (c["site_id"], c["type"]))
    unknown_findings = [
        {
            "code": "E_SITE",
            "severity": "error",
            "kind": "EVENT_SITE_NOT_REGISTERED",
            "site_id": sid,
            "message": f"事件流中出现登记表未登记的站点 {sid}（{count} 条事件）",
            "details": {"event_count": count},
        }
        for sid, count in sorted(unknown_sites.items())
    ]
    return cells, cell_events, unknown_findings
