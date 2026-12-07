"""链路状态切分与终端可观测状态判定（业务要求 3）。

- 按链路状态采样在观测窗口内做游程切分，得到每个终端的
  可用 / 断续 / 失联区间及每次状态切换时刻；
- 结合区间内事件到达（arrival_time）计数标注到达结论；
- 同一采样时刻链路结论与到达结论冲突时以链路状态为准，并登记冲突事件。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from . import config as C
from .inputs import Dataset
from .normalize import arrival_counts_by_ts, arrival_counts_in_range


def segment_link(ds: Dataset) -> dict[str, list[dict[str, Any]]]:
    """对每个终端的栅格采样做游程编码，输出连续区间 [start_min,end_min)。"""
    by_tid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in ds.link_samples:
        by_tid[s["terminal_id"]].append(s)
    segments: dict[str, list[dict[str, Any]]] = {}
    for tid, samples in by_tid.items():
        samples = sorted(samples, key=lambda s: s["t_min"])
        runs: list[dict[str, Any]] = []
        i = 0
        seg_idx = 0
        while i < len(samples):
            state = samples[i]["link_state"]
            j = i + 1
            while j < len(samples) and samples[j]["link_state"] == state:
                j += 1
            start_min = samples[i]["t_min"]
            if j < len(samples):
                end_min = samples[j]["t_min"]  # 下一段首个采样时刻即本段排他终点
            else:
                end_min = C.HORIZON_MIN
            seg_idx += 1
            runs.append({
                "segment_index": seg_idx,
                "terminal_id": tid,
                "state": state,
                "state_cn": C.LINK_STATE_CN[state],
                "start_min": start_min,
                "end_min": end_min,
                "start_ts": C.min_to_ts(start_min),
                "end_ts": C.min_to_ts(end_min),
                "duration_min": end_min - start_min,
                "sample_count": j - i,
            })
            i = j
        segments[tid] = runs
    return segments


def build_switches(segments: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """相邻区间状态变化即一次切换，输出切换时刻与前后状态。"""
    switches: list[dict[str, Any]] = []
    for tid in sorted(segments):
        runs = segments[tid]
        for prev, nxt in zip(runs, runs[1:]):
            if prev["state"] != nxt["state"]:
                switches.append({
                    "terminal_id": tid,
                    "t_min": nxt["start_min"],
                    "ts": nxt["start_ts"],
                    "from_state": prev["state"],
                    "from_state_cn": C.LINK_STATE_CN[prev["state"]],
                    "to_state": nxt["state"],
                    "to_state_cn": C.LINK_STATE_CN[nxt["state"]],
                })
    switches.sort(key=lambda s: (s["t_min"], s["terminal_id"]))
    return switches


def detect_conflicts(ds: Dataset, norm_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一采样时刻：链路为 lost 但有事件到达 -> 冲突，链路状态为主。"""
    arrivals_at = arrival_counts_by_ts(norm_events)
    conflicts: list[dict[str, Any]] = []
    for sample in ds.link_samples:
        tid, t_min, state = sample["terminal_id"], sample["t_min"], sample["link_state"]
        ids = arrivals_at.get((tid, t_min), [])
        if state == "lost" and ids:
            conflicts.append({
                "terminal_id": tid,
                "t_min": t_min,
                "sample_ts": sample["sample_ts"],
                "link_state": state,
                "link_state_cn": C.LINK_STATE_CN[state],
                "arrival_count": len(ids),
                "arrival_event_ids": sorted(ids),
                "arrival_conclusion": "arrivals_seen_means_link_carrying",
                "resolution": "link_state_primary",
                "resolution_note": "同时刻结论冲突，按链路采样判定为失联，到达事件登记为冲突证据",
            })
    conflicts.sort(key=lambda c: (c["t_min"], c["terminal_id"]))
    return conflicts


def assess_observability(ds: Dataset, segments: dict[str, list[dict[str, Any]]],
                         norm_events: list[dict[str, Any]],
                         conflicts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """逐区间标注到达情况，并汇总每个终端的可观测状态画像。"""
    conflict_at: dict[tuple[str, int], dict[str, Any]] = {
        (c["terminal_id"], c["t_min"]): c for c in conflicts}
    assessments: dict[str, dict[str, Any]] = {}
    for tid, runs in segments.items():
        annotated = []
        conflict_minutes = set()
        for run in runs:
            arrivals = arrival_counts_in_range(norm_events, tid,
                                               run["start_min"], run["end_min"])
            run_conflicts = [c for c in conflicts
                             if c["terminal_id"] == tid
                             and run["start_min"] <= c["t_min"] < run["end_min"]]
            for c in run_conflicts:
                conflict_minutes.add(c["t_min"])
            annotated.append({
                **run,
                "arrival_count": len(arrivals),
                "arrival_event_ids": [a["event_id"] for a in arrivals][:50],
                "arrival_conclusion": "有事件到达" if arrivals else "区间内无事件到达",
                "observable_state": run["state"],  # 链路为主：可观测状态类别取链路切分
                "observable_state_cn": run["state_cn"],
                "conflict_count": len(run_conflicts),
            })
        lost_minutes = sum(r["duration_min"] for r in runs if r["state"] == "lost")
        interm_minutes = sum(r["duration_min"] for r in runs if r["state"] == "intermittent")
        last_state = runs[-1]["state"] if runs else "unknown"
        if lost_minutes > 0:
            overall = "outaged"
            overall_cn = "存在失联区间"
        elif interm_minutes > 0:
            overall = "degraded"
            overall_cn = "存在断续区间"
        else:
            overall = "healthy"
            overall_cn = "链路全程可用"
        assessments[tid] = {
            "terminal_id": tid,
            "segments": annotated,
            "switch_count": sum(1 for a, b in zip(runs, runs[1:])
                                if a["state"] != b["state"]),
            "lost_minutes": lost_minutes,
            "intermittent_minutes": interm_minutes,
            "available_minutes": C.HORIZON_MIN - lost_minutes - interm_minutes,
            "conflict_count": len(conflict_minutes),
            "last_state": last_state,
            "last_state_cn": C.LINK_STATE_CN.get(last_state, last_state),
            "overall_status": overall,
            "overall_status_cn": overall_cn,
        }
    return assessments


def build_link_result(ds: Dataset, norm_events: list[dict[str, Any]]) -> dict[str, Any]:
    segments = segment_link(ds)
    switches = build_switches(segments)
    conflicts = detect_conflicts(ds, norm_events)
    assessments = assess_observability(ds, segments, norm_events, conflicts)
    return {"segments": segments, "switches": switches,
            "conflicts": conflicts, "assessments": assessments}
