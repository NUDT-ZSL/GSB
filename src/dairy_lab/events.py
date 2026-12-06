"""分离信号成分上的短时能量 + 谱平坦度事件检测与区间聚合。"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any

import numpy as np


@dataclass
class EventInterval:
    event_index: int
    channel: str
    start_frame: int
    end_frame: int
    start_s: float
    end_s: float
    duration_s: float
    trigger_type: str
    energy_peak: float
    flatness_peak: float
    candidate_frames: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def spectral_flatness(magnitude: np.ndarray, eps: float = 1e-12) -> np.ndarray:
    """逐帧谱平坦度（几何均值/算术均值），形状 (T,)。"""

    magnitude = np.maximum(magnitude, 0.0)
    log_mag = np.log(magnitude + eps)
    geometric_mean = np.exp(log_mag.mean(axis=0))
    arithmetic_mean = magnitude.mean(axis=0)
    return geometric_mean / (arithmetic_mean + eps)


def _robust_threshold(values: np.ndarray, mad_k: float, floor: float = 0.0) -> float:
    median = float(np.median(values))
    mad = float(np.median(np.abs(values - median)))
    return max(floor, median + mad_k * 1.4826 * mad)


def detect_event_intervals(
    channel: str,
    frame_times: np.ndarray,
    frame_span_s: float,
    separated_magnitude: np.ndarray,
    event_cfg: dict[str, Any],
) -> tuple[list[EventInterval], dict[str, np.ndarray | float]]:
    """返回聚合后的异常声事件区间与逐帧统计量（供报告/调试）。"""

    hop_s = float(np.median(np.diff(frame_times))) if len(frame_times) > 1 else frame_span_s / 2
    energy = np.sum(separated_magnitude ** 2, axis=0)
    log_energy = np.log1p(energy)
    flatness = spectral_flatness(separated_magnitude)

    energy_threshold = _robust_threshold(
        log_energy, float(event_cfg.get("energy_mad_k", 5.0))
    )
    flat_floor = float(event_cfg.get("flatness_threshold", 0.16))
    flat_adaptive = _robust_threshold(
        flatness, float(event_cfg.get("flatness_mad_k", 3.0)), floor=flat_floor
    )
    flat_threshold = max(flat_floor, flat_adaptive)

    energy_hit = log_energy > energy_threshold
    flat_hit = flatness > flat_threshold
    candidate = energy_hit | flat_hit

    min_duration_s = float(event_cfg.get("min_duration_s", 0.18))
    max_gap_s = float(event_cfg.get("max_gap_s", 0.12))
    min_frames = max(2, int(np.ceil(min_duration_s / hop_s)))
    max_gap_frames = max(0, int(np.ceil(max_gap_s / hop_s)))

    indices = np.where(candidate)[0]
    groups: list[tuple[int, int]] = []
    if len(indices):
        group_start = int(indices[0])
        group_end = int(indices[0])
        for current in indices[1:]:
            current = int(current)
            if current - group_end <= max_gap_frames + 1:
                group_end = current
            else:
                groups.append((group_start, group_end))
                group_start = group_end = current
        groups.append((group_start, group_end))

    events: list[EventInterval] = []
    for start_frame, end_frame in groups:
        frame_count = end_frame - start_frame + 1
        if frame_count < min_frames:
            continue
        frame_slice = slice(start_frame, end_frame + 1)
        e_hits = int(np.count_nonzero(energy_hit[frame_slice]))
        f_hits = int(np.count_nonzero(flat_hit[frame_slice]))
        both_hits = int(np.count_nonzero(energy_hit[frame_slice] & flat_hit[frame_slice]))
        if both_hits > 0 or (e_hits > 0 and f_hits > 0):
            trigger_type = "both"
        elif e_hits > 0:
            trigger_type = "energy"
        else:
            trigger_type = "flatness"
        events.append(EventInterval(
            event_index=len(events),
            channel=channel,
            start_frame=start_frame,
            end_frame=end_frame,
            start_s=float(frame_times[start_frame] - frame_span_s / 2.0),
            end_s=float(frame_times[end_frame] + frame_span_s / 2.0),
            duration_s=float((end_frame - start_frame + 1) * hop_s),
            trigger_type=trigger_type,
            energy_peak=float(np.max(log_energy[frame_slice])),
            flatness_peak=float(np.max(flatness[frame_slice])),
            candidate_frames=frame_count,
        ))

    stats = {
        "log_energy": log_energy,
        "flatness": flatness,
        "energy_hit": energy_hit,
        "flat_hit": flat_hit,
        "candidate": candidate,
        "energy_threshold": float(energy_threshold),
        "flatness_threshold": float(flat_threshold),
        "hop_s": hop_s,
        "min_frames": min_frames,
        "max_gap_frames": max_gap_frames,
    }
    return events, stats


def intervals_overlap(a_start: float, a_end: float,
                      b_start: float, b_end: float) -> float:
    """返回两个区间的交叠时长。"""

    return max(0.0, min(a_end, b_end) - max(a_start, b_start))
