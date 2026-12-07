"""终端—层级—事件规范化视图，并为每个事件标注所属覆盖窗口序号（业务要求 1）。"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from . import config as C
from .inputs import Dataset


def build_normalized_events(ds: Dataset) -> list[dict[str, Any]]:
    """把通过校验的事件对齐到任务（终端:层级）并标注覆盖窗口序号。"""
    view: list[dict[str, Any]] = []
    for ev in ds.events:
        t_min = ev["event_min"]
        if t_min is None:
            continue
        seq = C.window_seq_at(t_min)
        view.append({
            "event_id": ev["event_id"],
            "terminal_id": ev["terminal_id"],
            "level": ev["level"],
            "task_id": f"{ev['terminal_id']}:{ev['level']}",
            "event_ts": ev["event_ts"],
            "event_min": t_min,
            "arrival_ts": ev["arrival_ts"],
            "arrival_min": ev["arrival_min"],
            "window_seq": seq,
        })
    view.sort(key=lambda r: (r["event_min"], r["terminal_id"], r["level"], r["event_id"]))
    return view


def window_counts(norm_events: list[dict[str, Any]]) -> dict[tuple[str, int], int]:
    """(task_id, window_seq) -> 事件数（按 event_time 归入窗口）。"""
    counts: dict[tuple[str, int], int] = defaultdict(int)
    for rec in norm_events:
        counts[(rec["task_id"], rec["window_seq"])] += 1
    return dict(counts)


def arrival_counts_by_ts(norm_events: list[dict[str, Any]]) -> dict[tuple[str, int], list[str]]:
    """(terminal_id, arrival_min) -> 到达事件 id 列表（用于同时刻冲突判定）。"""
    out: dict[tuple[str, int], list[str]] = defaultdict(list)
    for rec in norm_events:
        if rec["arrival_min"] is not None:
            out[(rec["terminal_id"], rec["arrival_min"])].append(rec["event_id"])
    return dict(out)


def arrival_counts_in_range(norm_events: list[dict[str, Any]], terminal_id: str,
                            start_min: int, end_min: int) -> list[dict[str, Any]]:
    return [r for r in norm_events
            if r["terminal_id"] == terminal_id and r["arrival_min"] is not None
            and start_min <= r["arrival_min"] < end_min]
