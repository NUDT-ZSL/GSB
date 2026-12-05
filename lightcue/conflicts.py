"""时序冲突检测：三类情形分别判定、逐条记录、互不覆盖。

类型：
* ``same_time_occupancy``：两条 cue 在同一整数时刻（t_cs 相等）占用同一灯具；
* ``adjacent_too_close``：同一灯具上按时刻相邻的两条 cue，其起点间隔小于
  灯具台账声明的 ``min_interval_ms``；
* ``fade_overlap``：同一灯具上两条 cue 的淡入/淡出区间存在正长度重叠。

仅对“唯一解析成功”的灯具参与冲突判定；缺失/歧义灯位引用已在引用清单中记录，
不进入灯具级时序判定（诊断视图会注明跳过原因）。
"""
from __future__ import annotations

from itertools import combinations
from typing import Any, Dict, List, Optional


CONFLICT_SAME_TIME = "same_time_occupancy"
CONFLICT_ADJACENT = "adjacent_too_close"
CONFLICT_FADE_OVERLAP = "fade_overlap"

CONFLICT_TYPE_LABEL = {
    CONFLICT_SAME_TIME: "同刻争用",
    CONFLICT_ADJACENT: "相邻间隔过短",
    CONFLICT_FADE_OVERLAP: "淡入淡出重叠",
}


def fade_windows(entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    """返回一条 cue 在某灯具上的淡入/淡出区间（cs，半开语义由重叠判定处理）。"""
    t0 = int(entry["t_cs"])
    t1 = t0 + int(entry.get("duration_cs", 0))
    windows: List[Dict[str, Any]] = []
    fade_in = int(entry.get("fade_in_cs", 0))
    fade_out = int(entry.get("fade_out_cs", 0))
    if fade_in > 0:
        windows.append(
            {"kind": "fade_in", "start_cs": t0, "end_cs": t0 + fade_in}
        )
    if fade_out > 0 and t1 - fade_out >= t0:
        windows.append(
            {"kind": "fade_out", "start_cs": t1 - fade_out, "end_cs": t1}
        )
    return windows


def _pair_record(
    conflict_type: str,
    cue_a: Dict[str, Any],
    cue_b: Dict[str, Any],
    fixture_id: str,
    **extra: Any,
) -> Dict[str, Any]:
    record = {
        "conflict_type": conflict_type,
        "conflict_type_label": CONFLICT_TYPE_LABEL[conflict_type],
        "cue_ids": sorted([cue_a["cue_id"], cue_b["cue_id"]]),
        "cue_names": {
            cue_a["cue_id"]: cue_a.get("cue_name", cue_a["cue_id"]),
            cue_b["cue_id"]: cue_b.get("cue_name", cue_b["cue_id"]),
        },
        "fixture_id": fixture_id,
    }
    record.update(extra)
    return record


def detect_conflicts(
    occupancies: List[Dict[str, Any]],
    fixtures_by_id: Dict[str, List[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """occupancies 为每条 cue 的占用描述（含已唯一解析的 fixture_ids）。"""
    by_fixture: Dict[str, List[Dict[str, Any]]] = {}
    for occ in occupancies:
        for fixture_id in occ.get("fixture_ids", []):
            by_fixture.setdefault(str(fixture_id), []).append(occ)

    conflicts: List[Dict[str, Any]] = []
    for fixture_id, entries in by_fixture.items():
        fixture_records = fixtures_by_id.get(fixture_id, [])
        min_interval_ms = None
        if fixture_records:
            min_interval_ms = fixture_records[0].get("min_interval_ms")
        required_cs = (
            int(round(float(min_interval_ms) / 10.0))
            if min_interval_ms is not None
            else None
        )

        ordered = sorted(entries, key=lambda e: (int(e["t_cs"]), e["cue_id"]))

        # 类型二：同一时刻占用同一灯具（按时刻分组，组内两两成对）
        groups: Dict[int, List[Dict[str, Any]]] = {}
        for entry in ordered:
            groups.setdefault(int(entry["t_cs"]), []).append(entry)
        for t_cs, group in groups.items():
            for cue_a, cue_b in combinations(group, 2):
                conflicts.append(
                    _pair_record(
                        CONFLICT_SAME_TIME,
                        cue_a,
                        cue_b,
                        fixture_id,
                        at_cs=t_cs,
                        interval_cs=0,
                        basis=(
                            f"cue {cue_a['cue_id']} 与 {cue_b['cue_id']} "
                            f"均在 t={t_cs}cs 时刻占用灯具 {fixture_id}"
                        ),
                    )
                )

        # 类型一：相邻 cue 起点间隔小于灯具最小间隔（同刻对交由类型二判定）
        for prev, nxt in zip(ordered, ordered[1:]):
            delta = int(nxt["t_cs"]) - int(prev["t_cs"])
            if delta <= 0:
                continue
            if required_cs is not None and delta < required_cs:
                conflicts.append(
                    _pair_record(
                        CONFLICT_ADJACENT,
                        prev,
                        nxt,
                        fixture_id,
                        interval_cs=delta,
                        interval_ms=delta * 10,
                        required_min_cs=required_cs,
                        required_min_ms=min_interval_ms,
                        basis=(
                            f"灯具 {fixture_id} 最小间隔 {min_interval_ms}ms"
                            f"（{required_cs}cs）；相邻 cue {prev['cue_id']}@{prev['t_cs']}cs "
                            f"与 {nxt['cue_id']}@{nxt['t_cs']}cs 起点间隔 {delta}cs"
                            f"（{delta * 10}ms），{delta} < {required_cs}"
                        ),
                    )
                )

        # 类型三：淡入淡出区间相互重叠（同灯具任意两条 cue 的窗口两两比较）
        window_index = [
            (entry, fade_windows(entry)) for entry in ordered
        ]
        for (cue_a, windows_a), (cue_b, windows_b) in combinations(window_index, 2):
            for win_a in windows_a:
                for win_b in windows_b:
                    overlap = min(win_a["end_cs"], win_b["end_cs"]) - max(
                        win_a["start_cs"], win_b["start_cs"]
                    )
                    if overlap > 0:
                        conflicts.append(
                            _pair_record(
                            CONFLICT_FADE_OVERLAP,
                            cue_a,
                            cue_b,
                            fixture_id,
                            overlap_cs=overlap,
                            overlap_ms=overlap * 10,
                            window_a=win_a,
                            window_b=win_b,
                            basis=(
                                f"灯具 {fixture_id} 上 {cue_a['cue_id']} 的 "
                                f"{win_a['kind']} 区间 "
                                f"[{win_a['start_cs']},{win_a['end_cs']})cs 与 "
                                f"{cue_b['cue_id']} 的 {win_b['kind']} 区间 "
                                f"[{win_b['start_cs']},{win_b['end_cs']})cs "
                                f"重叠 {overlap}cs（{overlap * 10}ms）"
                            ),
                        )
                    )

    return sort_conflicts(conflicts)


def conflict_sort_key(record: Dict[str, Any]) -> tuple:
    return (
        record["conflict_type"],
        record["fixture_id"],
        tuple(record["cue_ids"]),
        record.get("at_cs", record.get("interval_cs", record.get("overlap_cs", -1))),
        json_safe_window(record.get("window_a")),
        json_safe_window(record.get("window_b")),
    )


def json_safe_window(window: Optional[Dict[str, Any]]) -> str:
    if not window:
        return ""
    return f"{window.get('kind')}:{window.get('start_cs')}-{window.get('end_cs')}"


def sort_conflicts(conflicts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(conflicts, key=conflict_sort_key)


def conflicts_for_cue(conflicts: List[Dict[str, Any]], cue_id: str) -> List[Dict[str, Any]]:
    return [record for record in conflicts if cue_id in record["cue_ids"]]
