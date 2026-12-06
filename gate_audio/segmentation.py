"""候选事件初切分：滑动历史分位数噪声底 + 自适应双门限。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .features import FeatureSequence


@dataclass(frozen=True)
class SegmentConfig:
    floor_window_s: float = 8.0      # 历史窗口长度
    floor_quantile: float = 0.2      # 噪声底分位数
    high_db: float = 5.0             # 高门限相对噪声底偏移
    low_db: float = 1.5              # 低门限相对噪声底偏移
    global_cap_db: float = 1.5       # 噪声底相对全局中位数的上限（抗长事件污染）
    smooth_frames: int = 5           # 门限判定前的能量平滑核
    min_duration_s: float = 0.10     # 短于该时长的尖峰不单独成事件
    merge_gap_s: float = 0.5         # 小于该间隔的相邻段先合并，交由重叠分离处理


def sliding_floor(energy_db: np.ndarray, cfg: SegmentConfig, hop_s: float) -> np.ndarray:
    win = max(3, int(round(cfg.floor_window_s / hop_s)))
    pad = np.full(win - 1, np.median(energy_db[:win]))
    padded = np.concatenate([pad, energy_db])
    windows = sliding_window_view(padded, win)
    floor = np.quantile(windows, cfg.floor_quantile, axis=1)
    cap = np.median(energy_db) + cfg.global_cap_db
    return np.minimum(floor, cap)


def _smooth(x: np.ndarray, k: int) -> np.ndarray:
    if k <= 1:
        return x
    kernel = np.ones(k) / k
    return np.convolve(x, kernel, mode="same")


def _islands(mask: np.ndarray) -> list:
    edges = np.diff(mask.astype(np.int8), prepend=0, append=0)
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    return list(zip(starts.tolist(), ends.tolist()))


def detect_candidates(feats: FeatureSequence, cfg: SegmentConfig | None = None) -> tuple:
    cfg = cfg or SegmentConfig()
    floor = sliding_floor(feats.energy_db, cfg, feats.cfg.hop_s)
    energy = _smooth(feats.energy_db, cfg.smooth_frames)
    high = floor + cfg.high_db
    low = floor + cfg.low_db
    candidates = []
    for start, end in _islands(energy > high):
        while start > 0 and energy[start - 1] > low[start - 1]:
            start -= 1
        while end < energy.shape[0] and energy[end] > low[end]:
            end += 1
        candidates.append([start, end])
    merged = []
    gap_frames = int(round(cfg.merge_gap_s / feats.cfg.hop_s))
    for cand in candidates:
        if merged and cand[0] - merged[-1][1] <= gap_frames:
            merged[-1][1] = cand[1]
        else:
            merged.append(list(cand))
    min_frames = max(1, int(round(cfg.min_duration_s / feats.cfg.hop_s)))
    merged = [c for c in merged if c[1] - c[0] >= min_frames]
    n_frames = feats.n_frames
    merged = [[max(0, s), min(n_frames, e)] for s, e in merged]
    merged.sort(key=lambda c: c[0])
    return merged, floor
