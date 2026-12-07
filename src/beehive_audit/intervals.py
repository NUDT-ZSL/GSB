"""双讲区间聚合：状态游程 -> 最大间断合并 -> 最短时长筛选 -> 巡检对齐。"""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import STATE_DOUBLE, AuditConfig
from .schedule import inspection_ids


@dataclass
class DoubleInterval:
    interval_id: str
    sample_id: str
    start_frame: int
    end_frame: int
    start_sample: int
    end_sample: int
    duration_samples: int
    constituent_runs: list[tuple[int, int]] = field(default_factory=list)
    merged_gap_frames: list[int] = field(default_factory=list)
    status: str = "accepted"          # accepted / dropped_short
    inspection_ids: str = ""
    inspection_times: str = ""
    aggregation_basis: str = ""

    def to_row(self) -> dict:
        return {
            "sample_id": self.sample_id,
            "interval_id": self.interval_id,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "start_sample": self.start_sample,
            "end_sample": self.end_sample,
            "duration_samples": self.duration_samples,
            "duration_sec": round(self.duration_samples / 8000.0, 4),
            "frame_count": self.end_frame - self.start_frame + 1,
            "constituent_hyst_runs": "|".join(f"{a}-{b}" for a, b in self.constituent_runs),
            "merged_gap_frames": "|".join(str(g) for g in self.merged_gap_frames),
            "min_duration_frames": self._min_frames,
            "aggregation_basis": self.aggregation_basis,
            "inspection_ids": self.inspection_ids,
            "inspection_times_sec": self.inspection_times,
            "inspection_count": len([x for x in self.inspection_ids.split(";") if x]),
            "status": self.status,
        }

    _min_frames: int = 0


def find_double_runs(hyst_states: list[str]) -> list[tuple[int, int]]:
    """返回 hysteresis 状态序列中连续 DOUBLE 的帧游程 [a, b]（含端点）。"""
    runs: list[tuple[int, int]] = []
    f = 0
    n = len(hyst_states)
    while f < n:
        if hyst_states[f] == STATE_DOUBLE:
            a = f
            while f + 1 < n and hyst_states[f + 1] == STATE_DOUBLE:
                f += 1
            runs.append((a, f))
        f += 1
    return runs


def aggregate_double_intervals(sample_id: str, hyst_states: list[str],
                               cfg: AuditConfig, schedule: list[dict] | None = None
                               ) -> list[DoubleInterval]:
    """按 max_gap_frames 合并相邻双讲游程，再按最短时长筛选。

    短暂抖动造成的相邻游程（间隔 <= max_gap）合并为同一区间，
    合并依据记录构成游程与实际间断帧数；过短候选标记 dropped_short。
    """
    runs = find_double_runs(hyst_states)
    groups: list[dict] = []
    for run in runs:
        if groups:
            prev = groups[-1]
            gap = run[0] - prev["runs"][-1][1] - 1
            if gap <= cfg.max_gap_frames:
                prev["runs"].append(run)
                prev["gaps"].append(gap)
                continue
        groups.append({"runs": [run], "gaps": []})

    intervals: list[DoubleInterval] = []
    accepted_index = 0
    for group in groups:
        first_run = group["runs"][0]
        last_run = group["runs"][-1]
        f0, f1 = first_run[0], last_run[1]
        start_sample = f0 * cfg.hop
        end_sample = (f1 + 1) * cfg.hop
        duration = end_sample - start_sample
        span_frames = f1 - f0 + 1
        short = span_frames < cfg.min_double_frames
        if short:
            interval_id = f"DI-{sample_id}-DROP{len(intervals) + 1:02d}"
            status = "dropped_short"
        else:
            accepted_index += 1
            interval_id = f"DI-{sample_id}-{accepted_index:02d}"
            status = "accepted"

        merged_note = ""
        if len(group["runs"]) > 1:
            merged_note = (f"合并{len(group['runs'])}个双讲游程，间断帧="
                           f"{','.join(map(str, group['gaps']))}<=max_gap={cfg.max_gap_frames}")
        basis = (f"hysteresis(enter={cfg.enter_confirm_frames},"
                 f"exit={cfg.exit_confirm_frames})+max_gap={cfg.max_gap_frames}帧+"
                 f"min_duration={cfg.min_double_frames}帧; 游程="
                 f"{','.join(f'[{a},{b}]' for a, b in group['runs'])}")
        if merged_note:
            basis = merged_note + "; " + basis
        if short:
            basis += f"; 跨度{span_frames}帧<最短{cfg.min_double_frames}帧 => dropped_short"

        ids, times = ("", "")
        if schedule is not None and status == "accepted":
            ids, times = inspection_ids(start_sample, end_sample, cfg.sample_rate, schedule)

        interval = DoubleInterval(
            interval_id=interval_id, sample_id=sample_id,
            start_frame=f0, end_frame=f1,
            start_sample=start_sample, end_sample=end_sample,
            duration_samples=duration,
            constituent_runs=tuple(group["runs"]),
            merged_gap_frames=tuple(group["gaps"]),
            status=status, inspection_ids=ids, inspection_times=times,
            aggregation_basis=basis,
        )
        interval._min_frames = cfg.min_double_frames
        intervals.append(interval)
    return intervals


def final_state_sequence(hyst_states: list[str], intervals: list[DoubleInterval]
                         ) -> list[str]:
    """区间投影：落入 accepted 区间采样跨度的帧统一标记 DOUBLE（含被合并的短间断）。"""
    final = list(hyst_states)
    for iv in intervals:
        if iv.status != "accepted":
            continue
        for f in range(iv.start_frame, iv.end_frame + 1):
            final[f] = STATE_DOUBLE
    return final
