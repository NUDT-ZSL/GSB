"""固定种子确定性样本生成器。

生成五类输入文件与内嵌真值 ``data/ground_truth.json``：

- terminals.csv       终端能力清单（层级能力、容量上限、电量策略占空比、补传缓冲）
- sampling_config.csv 分层采样配置（任务、覆盖窗口序号、起止、采样率、承载权重）
- events.csv          测量事件日志（event_time 为事件发生时刻，arrival_time 为边缘到达时刻）
- link_samples.csv    链路状态采样（10 分钟栅格，available/intermittent/lost）
- topology.csv        终端拓扑连接（无向边）

真值包含精确事件总量、逐窗口计数、链路中断起止与状态切换、缺口逐层级真值、
补传/不可恢复计数、同时刻冲突与刻意植入的装载错误。同一 seed 下字节级可复现。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from . import config as C


def _half_up2(x: float) -> float:
    return int(x * 100 + 0.5) / 100.0


# ---------------------------------------------------------------------------
# 终端花名册与植入剧情（手工设计，保证能力/容量/中断/迁移路径覆盖全部业务规则）
# episodes: (state, start_min, end_min)，边界均落在 10 分钟采样栅格上
# ---------------------------------------------------------------------------
TERMINAL_PLAN: list[dict[str, Any]] = [
    {"tid": "T01", "name": "野外终端-01", "gateway": "GW-A", "levels": ["L1", "L2", "L3", "L4"],
     "cap": 30, "max_tasks": 8, "duty": 1.00, "bf": 200, "activity": 1.00, "episodes": []},
    {"tid": "T02", "name": "野外终端-02", "gateway": "GW-A", "levels": ["L1", "L2", "L3", "L4"],
     "cap": 30, "max_tasks": 8, "duty": 1.00, "bf": 200, "activity": 1.00, "episodes": []},
    {"tid": "T03", "name": "野外终端-03", "gateway": "GW-A", "levels": ["L1", "L2", "L3", "L4"],
     "cap": 26, "max_tasks": 8, "duty": 0.90, "bf": 45, "activity": 1.10,
     "episodes": [("lost", 240, 420), ("intermittent", 600, 660)]},
    {"tid": "T04", "name": "野外终端-04", "gateway": "GW-B", "levels": ["L1", "L2", "L3", "L4"],
     "cap": 24, "max_tasks": 8, "duty": 1.00, "bf": 150, "activity": 0.95,
     "episodes": [("lost", 520, 600)]},
    {"tid": "T05", "name": "野外终端-05", "gateway": "GW-B", "levels": ["L1", "L2", "L3"],
     "cap": 22, "max_tasks": 6, "duty": 0.80, "bf": 40, "activity": 1.00,
     "episodes": [("intermittent", 300, 420), ("lost", 760, 900)]},
    {"tid": "T06", "name": "野外终端-06", "gateway": "GW-B", "levels": ["L1", "L2", "L3"],
     "cap": 22, "max_tasks": 6, "duty": 1.00, "bf": 120, "activity": 1.00,
     "episodes": [("lost", 1000, 1120)]},
    {"tid": "T07", "name": "低功耗终端-07", "gateway": "GW-B", "levels": ["L1", "L2"],
     "cap": 16, "max_tasks": 4, "duty": 0.55, "bf": 30, "activity": 0.90,
     "episodes": [("intermittent", 180, 300), ("lost", 820, 1020)]},
    {"tid": "T08", "name": "低功耗终端-08", "gateway": "GW-B", "levels": ["L1", "L2"],
     "cap": 16, "max_tasks": 4, "duty": 0.60, "bf": 20, "activity": 1.00,
     "episodes": [("lost", 480, 660)]},
    {"tid": "T09", "name": "野外终端-09", "gateway": "GW-A", "levels": ["L2", "L3", "L4"],
     "cap": 18, "max_tasks": 6, "duty": 1.00, "bf": 100, "activity": 1.00,
     "episodes": [("lost", 120, 200), ("intermittent", 1100, 1160)]},
    {"tid": "T10", "name": "野外终端-10", "gateway": "GW-A", "levels": ["L2", "L3", "L4"],
     "cap": 18, "max_tasks": 6, "duty": 0.90, "bf": 90, "activity": 1.00,
     "episodes": [("lost", 660, 780)]},
    {"tid": "T11", "name": "省电终端-11", "gateway": "GW-B", "levels": ["L1", "L2"],
     "cap": 14, "max_tasks": 4, "duty": 0.50, "bf": 25, "activity": 0.90,
     "episodes": [("lost", 900, 1100)]},
    {"tid": "T12", "name": "野外终端-12", "gateway": "GW-B", "levels": ["L1", "L2", "L3"],
     "cap": 20, "max_tasks": 6, "duty": 1.00, "bf": 120, "activity": 1.00,
     "episodes": [("intermittent", 540, 600)]},
]

TOPO_EDGES: list[tuple[str, str]] = [
    ("T01", "T03"), ("T01", "T07"), ("T01", "T11"),
    ("T02", "T11"), ("T02", "T12"),
    ("T03", "T05"), ("T03", "T09"),
    ("T04", "T06"), ("T04", "T10"),
    ("T05", "T06"), ("T05", "T08"), ("T05", "T09"),
    ("T06", "T10"),
    ("T07", "T08"), ("T07", "T12"),
    ("T08", "T10"),
    ("T09", "T10"),
    ("T11", "T12"),
]

# 特殊采样配置：整层全采的精确计数任务；极保守低采样率的宽置信区间任务
EXACT_TASKS = {"T01:L1", "T02:L2"}
SPARSE_RATE_OVERRIDE = {"T10:L4": [0.06, 0.06, 0.06, 0.06]}

# 刻意植入的装载错误（写入输入文件，真值记录期望被装载器识别的键）
INJECTED_CONFIG_ERRORS: list[dict[str, Any]] = [
    {"row": {"task_id": "T03-L9", "terminal_id": "T03", "level": "L9", "window_seq": "1",
             "window_start": C.min_to_ts(0), "window_end": C.min_to_ts(360),
             "sample_rate": "0.80", "load_units": "3"},
     "source": "sampling_config.csv", "terminal_id": "T03", "level": "L9",
     "field": "level", "code": "level_not_capable"},
    {"row": {"task_id": "T05-L1-W1", "terminal_id": "T05", "level": "L1", "window_seq": "1",
             "window_start": C.min_to_ts(0), "window_end": C.min_to_ts(360),
             "sample_rate": "1.25", "load_units": "6"},
     "source": "sampling_config.csv", "terminal_id": "T05", "level": "L1",
     "field": "sample_rate", "code": "rate_out_of_range"},
    {"row": {"task_id": "T07-L2-W2", "terminal_id": "T07", "level": "L2", "window_seq": "2",
             "window_start": C.min_to_ts(720), "window_end": C.min_to_ts(600),
             "sample_rate": "0.60", "load_units": "5"},
     "source": "sampling_config.csv", "terminal_id": "T07", "level": "L2",
     "field": "window_start", "code": "window_inverted"},
    {"row": {"task_id": "T09-L3-W3", "terminal_id": "T09", "level": "L3", "window_seq": "3",
             "window_start": C.min_to_ts(720), "window_end": C.min_to_ts(1080),
             "sample_rate": "", "load_units": "4"},
     "source": "sampling_config.csv", "terminal_id": "T09", "level": "L3",
     "field": "sample_rate", "code": "missing_field"},
    {"row": {"task_id": "T99-L1-W1", "terminal_id": "T99", "level": "L1", "window_seq": "1",
             "window_start": C.min_to_ts(0), "window_end": C.min_to_ts(360),
             "sample_rate": "0.50", "load_units": "6"},
     "source": "sampling_config.csv", "terminal_id": "T99", "level": "L1",
     "field": "terminal_id", "code": "terminal_unknown"},
    {"row": {"task_id": "T04-L4-W2", "terminal_id": "T04", "level": "L4", "window_seq": "2",
             "window_start": C.min_to_ts(360), "window_end": "",
             "sample_rate": "0.40", "load_units": "3"},
     "source": "sampling_config.csv", "terminal_id": "T04", "level": "L4",
     "field": "window_end", "code": "missing_field"},
]

INJECTED_EVENT_ERRORS: list[dict[str, Any]] = [
    {"row": {"event_id": "EV-BAD-1", "terminal_id": "T98", "level": "L1",
             "event_time": C.min_to_ts(100), "arrival_time": C.min_to_ts(101)},
     "source": "events.csv", "terminal_id": "T98", "level": "L1",
     "field": "terminal_id", "code": "terminal_unknown"},
    {"row": {"event_id": "EV-BAD-2", "terminal_id": "T01", "level": "L7",
             "event_time": C.min_to_ts(200), "arrival_time": C.min_to_ts(201)},
     "source": "events.csv", "terminal_id": "T01", "level": "L7",
     "field": "level", "code": "level_not_capable"},
    {"row": {"event_id": "EV-BAD-3", "terminal_id": "T02", "level": "L2",
             "event_time": "", "arrival_time": C.min_to_ts(300)},
     "source": "events.csv", "terminal_id": "T02", "level": "L2",
     "field": "event_time", "code": "missing_field"},
]

# 同时刻链路/到达冲突探针：到达时刻恰好落在某 lost 采样栅格上
CONFLICT_PROBES = [
    {"terminal_id": "T03", "level": "L1", "event_t": 359, "arrival_t": 360},
    {"terminal_id": "T08", "level": "L2", "event_t": 539, "arrival_t": 540},
    {"terminal_id": "T07", "level": "L1", "event_t": 899, "arrival_t": 900},
]


def build_segments(episodes: list[tuple[str, int, int]]) -> list[dict[str, Any]]:
    """把植入剧情展开为覆盖全天的连续状态段 [start,end,state)。"""
    eps = sorted(episodes, key=lambda x: x[1])
    segs: list[dict[str, Any]] = []
    cur = 0
    for state, start, end in eps:
        if start < cur or end <= start or end > C.HORIZON_MIN:
            raise ValueError(f"非法链路剧情: {state} {start}-{end} cur={cur}")
        if start > cur:
            segs.append({"start": cur, "end": start, "state": "available"})
        segs.append({"start": start, "end": end, "state": state})
        cur = end
    if cur < C.HORIZON_MIN:
        segs.append({"start": cur, "end": C.HORIZON_MIN, "state": "available"})
    return segs


def state_at(segments: list[dict[str, Any]], t_min: int) -> str:
    for seg in segments:
        if seg["start"] <= t_min < seg["end"]:
            return seg["state"]
    return segments[-1]["state"]


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, lineterminator="\n",
                               extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def generate_all(data_dir: str | Path | None = None, seed: int = C.SEED) -> dict[str, Any]:
    """生成全部确定性输入与真值，返回真值字典。"""
    data_dir = Path(data_dir) if data_dir else C.DATA_DIR
    data_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)

    seed_config = {
        "seed": seed,
        "base_ts": C.BASE_TS,
        "horizon_minutes": C.HORIZON_MIN,
        "grid_minutes": C.GRID_MIN,
        "window_minutes": C.WINDOW_MIN,
        "n_windows": C.N_WINDOWS,
        "levels": C.LEVELS,
        "level_intensity_per_min": C.LEVEL_INTENSITY,
        "level_load_units": C.LEVEL_LOAD,
        "rate_base": C.RATE_BASE,
        "window_rate_multiplier": C.WINDOW_RATE_MULT,
        "ci_z": C.Z99,
        "ci_max_rel_width": C.CI_MAX_REL_WIDTH,
        "min_observed_samples": C.MIN_OBSERVED_SAMPLES,
        "generator_version": "1.0",
    }
    (data_dir / "seed_config.json").write_text(
        json.dumps(seed_config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    plan_by_tid = {p["tid"]: p for p in TERMINAL_PLAN}
    neighbors: dict[str, list[str]] = {p["tid"]: [] for p in TERMINAL_PLAN}
    for a, b in TOPO_EDGES:
        neighbors[a].append(b)
        neighbors[b].append(a)
    for tid in neighbors:
        neighbors[tid] = sorted(neighbors[tid])

    # ---- terminals.csv -----------------------------------------------------
    term_rows = [{
        "terminal_id": p["tid"],
        "terminal_name": p["name"],
        "gateway_id": p["gateway"],
        "supported_levels": ";".join(p["levels"]),
        "capacity_units": p["cap"],
        "max_tasks": p["max_tasks"],
        "report_duty": f"{p['duty']:.2f}",
        "backfill_capacity": p["bf"],
        "activity_factor": f"{p['activity']:.2f}",
    } for p in TERMINAL_PLAN]
    _write_csv(data_dir / "terminals.csv",
               ["terminal_id", "terminal_name", "gateway_id", "supported_levels",
                "capacity_units", "max_tasks", "report_duty", "backfill_capacity",
                "activity_factor"], term_rows)

    # ---- topology.csv -----------------------------------------------------
    topo_rows = [{"edge_id": f"E{i + 1:02d}", "terminal_a": a, "terminal_b": b,
                  "edge_type": "mesh"} for i, (a, b) in enumerate(TOPO_EDGES)]
    _write_csv(data_dir / "topology.csv",
               ["edge_id", "terminal_a", "terminal_b", "edge_type"], topo_rows)

    # ---- link_samples.csv + 链路真值 -------------------------------------
    link_rows: list[dict[str, Any]] = []
    link_truth: dict[str, Any] = {}
    segments_by_tid: dict[str, list[dict[str, Any]]] = {}
    for p in TERMINAL_PLAN:
        tid = p["tid"]
        segs = build_segments(p["episodes"])
        segments_by_tid[tid] = segs
        switches = []
        for i in range(len(segs) - 1):
            if segs[i]["state"] != segs[i + 1]["state"]:
                switches.append({"t_min": segs[i]["end"],
                                 "ts": C.min_to_ts(segs[i]["end"]),
                                 "from_state": segs[i]["state"],
                                 "to_state": segs[i + 1]["state"]})
        lost_intervals = [{"gap_id": f"G{tid}-{i + 1}", "start_min": s["start"],
                           "end_min": s["end"], "start_ts": C.min_to_ts(s["start"]),
                           "end_ts": C.min_to_ts(s["end"])}
                          for i, s in enumerate(segs) if s["state"] == "lost"]
        link_truth[tid] = {
            "segments": [{**s, "start_ts": C.min_to_ts(s["start"]),
                          "end_ts": C.min_to_ts(s["end"])} for s in segs],
            "switches": switches,
            "lost_intervals": lost_intervals,
        }
        for t in range(0, C.HORIZON_MIN + 1, C.GRID_MIN):
            state = state_at(segs, min(t, C.HORIZON_MIN - 1)) if t < C.HORIZON_MIN \
                else segs[-1]["state"]
            idx = (t // C.GRID_MIN) % 8
            if state == "available":
                rtt = 20 + idx * 7
                dbm = -58 - (t // C.GRID_MIN % 6)
            elif state == "intermittent":
                rtt = 180 + idx * 90
                dbm = -84 - (t // C.GRID_MIN % 5)
            else:
                rtt = ""
                dbm = -118 - (t // C.GRID_MIN % 3)
            link_rows.append({"terminal_id": tid, "sample_ts": C.min_to_ts(t),
                              "link_state": state, "rtt_ms": rtt, "signal_dbm": dbm})
    _write_csv(data_dir / "link_samples.csv",
               ["terminal_id", "sample_ts", "link_state", "rtt_ms", "signal_dbm"], link_rows)

    # ---- sampling_config.csv + 事件生成 + 缺口真值 ------------------------
    config_rows: list[dict[str, Any]] = []
    tasks_meta: dict[str, Any] = {}
    truth_totals: dict[str, Any] = {}
    gap_truth: list[dict[str, Any]] = []
    good_events: list[dict[str, Any]] = []

    # gap 真值累加器: (tid, gap_id, level) -> 真实事件数
    gap_true_acc: dict[tuple[str, str, str], int] = {}
    # gap 待补传采样事件: (tid, gap_id, level) -> [event_t,...]
    gap_pending: dict[tuple[str, str, str], list[int]] = {}

    for p in TERMINAL_PLAN:
        tid = p["tid"]
        duty, activity, bf = p["duty"], p["activity"], p["bf"]
        segs = segments_by_tid[tid]
        lost_gaps = link_truth[tid]["lost_intervals"]
        gap_id_by_seg: dict[int, str] = {g["start_min"]: g["gap_id"] for g in lost_gaps}

        for level in p["levels"]:
            task_id = f"{tid}:{level}"
            load = C.LEVEL_LOAD[level]
            if task_id in EXACT_TASKS:
                rates = [1.0, 1.0, 1.0, 1.0]
                exact = True
                sparse = False
            elif task_id in SPARSE_RATE_OVERRIDE:
                rates = list(SPARSE_RATE_OVERRIDE[task_id])
                exact = False
                sparse = True
            else:
                rates = [_half_up2(C.RATE_BASE[level] * m) for m in C.WINDOW_RATE_MULT]
                exact = False
                sparse = False

            win_meta = []
            win_truth = []
            task_true = 0
            task_sampled = 0
            task_arrived = 0
            for wseq in range(1, C.N_WINDOWS + 1):
                ws, we = C.window_bounds(wseq)
                rate_cfg = rates[wseq - 1]
                rate_eff = round(rate_cfg * duty, 6)
                config_rows.append({
                    "task_id": task_id, "terminal_id": tid, "level": level,
                    "window_seq": wseq, "window_start": C.min_to_ts(ws),
                    "window_end": C.min_to_ts(we), "sample_rate": f"{rate_cfg:.2f}",
                    "load_units": load,
                })
                lam = C.LEVEL_INTENSITY[level] * activity * C.WINDOW_MIN
                n_true = int(rng.poisson(lam))
                task_true += n_true
                times = rng.integers(ws, we, size=n_true) if n_true else np.array([], dtype=int)
                # 真实事件按链路状态归类（含未被抽样的事件，用于缺口真值）
                for et in times:
                    et_i = int(et)
                    st = state_at(segs, et_i)
                    if st == "lost":
                        gid = gap_id_by_seg[_find_lost_start(segs, et_i)]
                        key = (tid, gid, level)
                        gap_true_acc[key] = gap_true_acc.get(key, 0) + 1
                keep = rng.random(n_true) < rate_eff if n_true else np.array([], dtype=float)
                sampled_times = [int(t) for t, k in zip(times, keep) if bool(k)]
                task_sampled += len(sampled_times)
                win_sampled = 0
                win_arrived = 0
                for et in sampled_times:
                    st = state_at(segs, et)
                    if st == "lost":
                        gid = gap_id_by_seg[_find_lost_start(segs, et)]
                        gap_pending.setdefault((tid, gid, level), []).append(et)
                    else:
                        delay = int(rng.integers(0, 3))
                        at = min(et + 1 + delay, C.HORIZON_MIN)
                        good_events.append({"terminal_id": tid, "level": level,
                                            "event_t": et, "arrival_t": at,
                                            "delivery_mode": "realtime", "probe": False})
                        win_arrived += 1
                win_sampled = len(sampled_times)
                task_arrived += win_arrived
                win_meta.append({"window_seq": wseq, "start_min": ws, "end_min": we,
                                 "start_ts": C.min_to_ts(ws), "end_ts": C.min_to_ts(we),
                                 "rate_config": rate_cfg, "report_duty": duty,
                                 "rate_effective": rate_eff})
                win_truth.append({"window_seq": wseq, "true_n": n_true,
                                  "sampled_n": win_sampled, "arrived_realtime_n": win_arrived})
            tasks_meta[task_id] = {"task_id": task_id, "terminal_id": tid, "level": level,
                                   "load_units": load, "exact_full_sampling": exact,
                                   "sparse_low_rate": sparse, "windows": win_meta}
            truth_totals[task_id] = {"true_total": task_true,
                                     "sampled_total": task_sampled,
                                     "arrived_realtime_total": task_arrived,
                                     "windows": win_truth}

        # 缺口补传：逐 gap、逐层级按缓冲配额补传，超出部分不可恢复
        for g in lost_gaps:
            gid, gs, ge = g["gap_id"], g["start_min"], g["end_min"]
            for level in p["levels"]:
                key = (tid, gid, level)
                pending = sorted(gap_pending.get(key, []))
                p_count = len(pending)
                cap = int(bf)
                delivered_times = pending[:cap]
                unrecoverable = pending[cap:]
                b_count = len(delivered_times)
                u_count = len(unrecoverable)
                truth_true_gap = gap_true_acc.get(key, 0)
                for et in delivered_times:
                    offset = int(rng.integers(1, 21))
                    at = min(ge + offset, C.HORIZON_MIN)
                    good_events.append({"terminal_id": tid, "level": level,
                                        "event_t": et, "arrival_t": at,
                                        "delivery_mode": "backfill", "probe": False})
                    truth_totals[f"{tid}:{level}"]["arrived_realtime_total"] += 0  # noqa
                # 补传事件计入日志到达总量（按 event_time 所属窗口由内核归一化）
                truth_totals[f"{tid}:{level}"]["backfilled_total"] = \
                    truth_totals[f"{tid}:{level}"].get("backfilled_total", 0) + b_count
                truth_totals[f"{tid}:{level}"]["unrecoverable_total"] = \
                    truth_totals[f"{tid}:{level}"].get("unrecoverable_total", 0) + u_count
                gap_truth.append({"gap_id": gid, "terminal_id": tid, "level": level,
                                  "start_min": gs, "end_min": ge,
                                  "start_ts": g["start_ts"], "end_ts": g["end_ts"],
                                  "true_events_in_gap": truth_true_gap,
                                  "sampled_pending": p_count,
                                  "backfilled": b_count,
                                  "unrecoverable": u_count,
                                  "backfill_capacity": cap,
                                  "recoverable": u_count == 0})

    # ---- 冲突探针事件 -----------------------------------------------------
    for probe in CONFLICT_PROBES:
        good_events.append({"terminal_id": probe["terminal_id"], "level": probe["level"],
                            "event_t": probe["event_t"], "arrival_t": probe["arrival_t"],
                            "delivery_mode": "probe", "probe": True})

    # ---- events.csv（合法事件排序后赋稳定 ID；坏行追加） -------------------
    good_events.sort(key=lambda e: (e["event_t"], e["terminal_id"], e["level"],
                                   e["arrival_t"]))
    event_rows: list[dict[str, Any]] = []
    for i, ev in enumerate(good_events, start=1):
        ev["event_id"] = f"EV-{i:06d}"
        event_rows.append({"event_id": ev["event_id"], "terminal_id": ev["terminal_id"],
                          "level": ev["level"], "event_time": C.min_to_ts(ev["event_t"]),
                          "arrival_time": C.min_to_ts(ev["arrival_t"])})
    for bad in INJECTED_EVENT_ERRORS:
        event_rows.append(bad["row"])
    _write_csv(data_dir / "events.csv",
               ["event_id", "terminal_id", "level", "event_time", "arrival_time"], event_rows)

    # ---- sampling_config.csv（合法配置 + 植入坏行） ------------------------
    for bad in INJECTED_CONFIG_ERRORS:
        config_rows.append(bad["row"])
    _write_csv(data_dir / "sampling_config.csv",
               ["task_id", "terminal_id", "level", "window_seq", "window_start",
                "window_end", "sample_rate", "load_units"], config_rows)

    # ---- 期望冲突（用与内核相同的同时刻规则在生成侧独立计算） -------------
    sample_state_at_ts: dict[tuple[str, int], str] = {}
    for row in link_rows:
        sample_state_at_ts[(row["terminal_id"], C.ts_to_min(row["sample_ts"]))] = row["link_state"]
    arrivals_at: dict[tuple[str, int], list[str]] = {}
    for ev in good_events:
        key = (ev["terminal_id"], ev["arrival_t"])
        arrivals_at.setdefault(key, []).append(ev.get("event_id") or "PENDING")
    expected_conflicts = []
    for (tid, t_min), state in sorted(sample_state_at_ts.items()):
        if state == "lost" and (tid, t_min) in arrivals_at:
            ids = []
            for ev in good_events:
                if ev["terminal_id"] == tid and ev["arrival_t"] == t_min:
                    ids.append(ev["event_id"])
            expected_conflicts.append({"terminal_id": tid, "t_min": t_min,
                                       "sample_ts": C.min_to_ts(t_min),
                                       "link_state": state, "arrival_event_ids": sorted(ids),
                                       "resolution": "link_state_primary"})

    injected_errors = [{"source": e["source"], "terminal_id": e["terminal_id"],
                       "level": e["level"], "field": e["field"], "code": e["code"],
                       "task_id": e["row"].get("task_id", ""),
                       "event_id": e["row"].get("event_id", "")}
                      for e in INJECTED_CONFIG_ERRORS + INJECTED_EVENT_ERRORS]

    truth = {
        "seed": seed,
        "base_ts": C.BASE_TS,
        "horizon_minutes": C.HORIZON_MIN,
        "grid_minutes": C.GRID_MIN,
        "window_minutes": C.WINDOW_MIN,
        "levels": C.LEVELS,
        "terminals": {p["tid"]: {k: v for k, v in p.items() if k != "episodes"} |
                      {"supported_levels": p["levels"], "neighbors": neighbors[p["tid"]],
                       "episodes": [{"state": s, "start_min": a, "end_min": b}
                                    for s, a, b in p["episodes"]]}
                      for p in TERMINAL_PLAN},
        "topology_edges": [{"edge_id": f"E{i + 1:02d}", "terminal_a": a, "terminal_b": b}
                           for i, (a, b) in enumerate(TOPO_EDGES)],
        "tasks": tasks_meta,
        "truth_totals": truth_totals,
        "link_truth": link_truth,
        "gaps": gap_truth,
        "expected_conflicts": expected_conflicts,
        "injected_errors": injected_errors,
        "scenario_design": {
            "exact_tasks": sorted(EXACT_TASKS),
            "sparse_tasks": sorted(SPARSE_RATE_OVERRIDE.keys()),
            "designed_defer_tasks": ["T07:L1", "T08:L1"],
            "designed_migrations": {
                "T03:L1": "T01", "T03:L2": "T01",
                "T05:L1": "T06", "T05:L2": "T09",
                "T07:L2": "T12", "T08:L2": "T10",
                "T11:L1": "T02", "T11:L2": "T02", "T10:L4": "T04"},
        },
    }
    (data_dir / "ground_truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return truth


def _find_lost_start(segs: list[dict[str, Any]], t_min: int) -> int:
    for seg in segs:
        if seg["state"] == "lost" and seg["start"] <= t_min < seg["end"]:
            return seg["start"]
    raise RuntimeError("event 未落在 lost 段内")


def load_truth(data_dir: str | Path | None = None) -> dict[str, Any]:
    data_dir = Path(data_dir) if data_dir else C.DATA_DIR
    return json.loads((data_dir / "ground_truth.json").read_text(encoding="utf-8"))
