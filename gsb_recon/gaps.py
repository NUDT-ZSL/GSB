"""链路中断缺口外推与补传能力判定（业务要求 4）。

对每个失联区间 G 与终端支持的每个层级：
1. 取相邻可用链路区间内同层级事件（按 event_time 对齐，避免补传迟到事件污染）。
   相邻区间可能横跨不同采样率窗口，按泊松抽稀模型 ``k_s ~ Poisson(lambda*d_s*r_s)``
   估计真实事件强度，pooled MLE 为 ``lambda_hat = sum(k_s) / sum(d_s*r_s)``；
2. 外推缺口真实事件量 ``G_point = lambda_hat * D_G``，不确定度同时包含相邻速率
   估计波动与缺口自身泊松波动，给出缺口计数上下界；
3. 用该层级整个观测窗口内的采样率下限 r_floor 约束外推幅度：保守上界按
   缺口样本上界 / r_floor 锚定；
4. 缺口内预期采样样本量 ``A = G_point * r_gap`` 与终端补传缓冲
   backfill_capacity 比较，输出可补传窗口列表、补传量与不可恢复区间/上下界。
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from . import config as C
from .inputs import Dataset


def overlap_weighted_rate(windows: list[dict[str, Any]], start_min: int,
                          end_min: int) -> float:
    total_overlap = 0
    weighted = 0.0
    for w in windows:
        ov = max(0, min(end_min, w["end_min"]) - max(start_min, w["start_min"]))
        if ov > 0:
            total_overlap += ov
            weighted += ov * float(w["rate_effective"])
    return weighted / total_overlap if total_overlap > 0 else 1.0


def _window_seqs_for_backfill(recon_task: dict[str, Any], recover_min: int) -> list[dict[str, Any]]:
    primary = C.window_seq_at(recover_min)
    seqs = [primary]
    if primary + 1 <= C.N_WINDOWS:
        seqs.append(primary + 1)
    by_seq = {w["window_seq"]: w for w in recon_task["window_synthesis"]}
    return [{"window_seq": s,
             "window_start_ts": by_seq[s]["start_ts"], "window_end_ts": by_seq[s]["end_ts"],
             "rate_config": by_seq[s]["rate_config"],
             "rate_effective": by_seq[s]["rate_effective"],
             "role": "primary_backfill_window" if s == primary else "secondary_backfill_window"}
            for s in seqs if s in by_seq]


def build_gap_diagnostics(ds: Dataset, norm_events: list[dict[str, Any]],
                          link_result: dict[str, Any], recon: dict[str, dict[str, Any]],
                          z: float = C.Z99) -> dict[str, Any]:
    events_by_task: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in norm_events:
        events_by_task[rec["task_id"]].append(rec)

    gap_records: list[dict[str, Any]] = []
    corrections: dict[str, dict[str, float]] = {}

    for tid in sorted(ds.terminals):
        term = ds.terminals[tid]
        runs = link_result["segments"].get(tid, [])
        lost_runs = [(idx, run) for idx, run in enumerate(runs) if run["state"] == "lost"]
        for run_index, gap in lost_runs:
            gap_id = f"G{tid}-{gap['segment_index']}"
            g0, g1 = gap["start_min"], gap["end_min"]
            prev_avail = next((r for r in reversed(runs[:run_index])
                               if r["state"] == "available"),
                              runs[run_index - 1] if run_index > 0 else None)
            next_avail = next((r for r in runs[run_index + 1:]
                               if r["state"] == "available"),
                              runs[run_index + 1] if run_index + 1 < len(runs) else None)
            adj_segments = [r for r in (prev_avail, next_avail) if r is not None]
            d_adj = sum(r["duration_min"] for r in adj_segments)
            d_gap = g1 - g0

            for level in term["supported_levels"]:
                task_id = f"{tid}:{level}"
                rt = recon.get(task_id)
                if rt is None:
                    continue
                windows = rt["window_synthesis"]
                r_floor = float(rt["rate_floor_effective"])
                r_gap = overlap_weighted_rate(windows, g0, g1)

                k_adj = 0
                exposure = 0.0
                for seg in adj_segments:
                    r_seg = overlap_weighted_rate(windows, seg["start_min"], seg["end_min"])
                    k_seg = sum(1 for e in events_by_task.get(task_id, [])
                                if e["event_min"] is not None
                                and seg["start_min"] <= e["event_min"] < seg["end_min"])
                    k_adj += k_seg
                    exposure += seg["duration_min"] * r_seg

                q = (k_adj / d_adj) if d_adj > 0 else 0.0
                lambda_hat = (k_adj / exposure) if exposure > 0 else (q / r_gap if r_gap else 0.0)
                se_lambda = (math.sqrt(k_adj) / exposure) if exposure > 0 else 0.0

                g_point = lambda_hat * d_gap
                se_g = math.sqrt((d_gap * se_lambda) ** 2 + max(0.0, g_point))
                gap_low = max(0.0, g_point - z * se_g)
                gap_high_stat = g_point + z * se_g

                a_point = g_point * r_gap
                se_a = math.sqrt((d_gap * r_gap * se_lambda) ** 2 + max(0.0, a_point))
                a_low = max(0.0, a_point - z * se_a)
                a_high = a_point + z * se_a

                floor_upper = (a_high / r_floor) if r_floor > 0 else gap_high_stat
                gap_high = max(gap_high_stat, floor_upper)

                cap = int(term["backfill_capacity"])
                p_low, p_high = a_low, a_high
                unrec_point = max(0.0, a_point - cap)
                unrec_low = max(0.0, p_low - cap)
                unrec_high = max(0.0, p_high - cap)
                unrecoverable_flag = a_point > cap
                backfill_windows = _window_seqs_for_backfill(rt, g1)
                adj_window_seqs = sorted({
                    w["window_seq"] for seg in adj_segments for w in windows
                    if max(0, min(seg["end_min"], w["end_min"])
                           - max(seg["start_min"], w["start_min"])) > 0})
                rec = {
                    "gap_id": gap_id,
                    "terminal_id": tid,
                    "level": level,
                    "task_id": task_id,
                    "gap_start_min": g0,
                    "gap_end_min": g1,
                    "gap_start_ts": C.min_to_ts(g0),
                    "gap_end_ts": C.min_to_ts(g1),
                    "gap_duration_min": d_gap,
                    "adjacent_segments": [{"start_ts": r["start_ts"], "end_ts": r["end_ts"],
                                           "state": r["state"]} for r in adj_segments],
                    "adjacent_window_seqs": adj_window_seqs,
                    "adjacent_event_count": k_adj,
                    "adjacent_duration_min": d_adj,
                    "arrival_rate_per_min": round(q, 5),
                    "lambda_true_per_min": round(lambda_hat, 5),
                    "estimated_sampled_gap": round(a_point, 2),
                    "r_gap_effective": round(r_gap, 4),
                    "rate_floor_effective": round(r_floor, 4),
                    "rate_floor_config": rt["rate_floor_config"],
                    "gap_count_point": round(g_point, 2),
                    "gap_count_low": round(gap_low, 2),
                    "gap_count_high": round(gap_high, 2),
                    "ci_z": z,
                    "backfill_capacity": cap,
                    "backfill_windows": backfill_windows,
                    "primary_backfill_window_seq": backfill_windows[0]["window_seq"]
                        if backfill_windows else None,
                    "backfilled_estimate": round(min(a_point, cap), 2),
                    "unrecoverable_point": round(unrec_point, 2),
                    "unrecoverable_low": round(unrec_low, 2),
                    "unrecoverable_high": round(unrec_high, 2),
                    "unrecoverable_flag": bool(unrecoverable_flag),
                    "capacity_exceeded_conservative": bool(p_high > cap),
                }
                gap_records.append(rec)

                corr = corrections.setdefault(task_id, {"unrec_true_point": 0.0,
                                                        "unrec_true_low": 0.0,
                                                        "unrec_true_high": 0.0})
                corr["unrec_true_point"] += unrec_point / r_gap if r_gap > 0 else unrec_point
                corr["unrec_true_low"] += unrec_low / r_gap if r_gap > 0 else unrec_low
                corr["unrec_true_high"] += unrec_high / r_floor if r_floor > 0 else unrec_high

    by_gap: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in gap_records:
        if rec["unrecoverable_flag"]:
            by_gap[rec["gap_id"]].append(rec)
    unrecoverable_intervals = []
    for gap_id in sorted(by_gap):
        recs = by_gap[gap_id]
        first = recs[0]
        unrecoverable_intervals.append({
            "gap_id": gap_id,
            "terminal_id": first["terminal_id"],
            "gap_start_ts": first["gap_start_ts"],
            "gap_end_ts": first["gap_end_ts"],
            "gap_start_min": first["gap_start_min"],
            "gap_end_min": first["gap_end_min"],
            "affected_levels": sorted(r["level"] for r in recs),
            "affected_tasks": sorted(r["task_id"] for r in recs),
            "unrecoverable_sampled_point": round(
                sum(r["unrecoverable_point"] for r in recs), 2),
            "reason": "缺口待补传样本超过终端补传缓冲上限，超出部分不可恢复",
        })

    return {"gap_records": gap_records,
            "unrecoverable_intervals": unrecoverable_intervals,
            "corrections": corrections}
