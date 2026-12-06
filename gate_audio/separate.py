"""重叠 / 紧邻事件分离。

按能量爬升形态（导数峰）与频谱平稳度差异，把合并候选中的
紧邻持续事件拆开，并把叠在持续背景上的短促敲击单独标注。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .features import FeatureSequence


@dataclass
class SubEvent:
    start_frame: int
    end_frame: int
    overlap: bool = False            # 是否为叠加在持续事件上的子事件
    contains_overlap: bool = False   # 是否内部含有被分离出的子事件
    note: str = ""
    extra: dict = field(default_factory=dict)


def _median_smooth(x: np.ndarray, k: int) -> np.ndarray:
    k = max(1, k) | 1
    pad = k // 2
    padded = np.pad(x, pad, mode="edge")
    return np.median(sliding_window_view(padded, k), axis=1)


def _mean_smooth(x: np.ndarray, k: int) -> np.ndarray:
    k = max(1, k)
    kernel = np.ones(k) / k
    return np.convolve(x, kernel, mode="same")


def _split_valleys(energy: np.ndarray, floor: np.ndarray, s: int, e: int,
                   margin: int, depth_db: float) -> list:
    if e - s < 2 * margin + 3:
        return [[s, e]]
    seg = energy[s:e]
    smooth = _mean_smooth(seg, max(3, margin // 4))
    interior = smooth[margin:-margin]
    v = int(np.argmin(interior)) + margin
    left_peak = smooth[:v].max()
    right_peak = smooth[v:].max()
    valley = smooth[v]
    near_floor = valley <= float(np.median(floor[s:e])) + 3.0
    deep = min(left_peak, right_peak) - valley >= depth_db
    if near_floor and deep:
        return [[s, s + v], [s + v, e]]
    return [[s, e]]


def _extract_nested_knocks(feats: FeatureSequence, s: int, e: int,
                           floor: np.ndarray, hop_s: float) -> tuple:
    if (e - s) * hop_s < 1.0:
        return []
    energy = feats.energy_db
    ratio = feats.band_ratio_db
    wide = max(3, int(round(0.4 / hop_s)))
    e_base = _median_smooth(energy[s:e], wide)
    r_base = _median_smooth(ratio[s:e], wide)
    crest = energy[s:e] - e_base
    spike = ratio[s:e] - r_base
    mask = (spike > 8.0) & (crest > 1.5)
    edges = np.diff(mask.astype(np.int8), prepend=0, append=0)
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    knocks = []
    min_len = max(2, int(round(0.03 / hop_s)))
    max_len = int(round(0.65 / hop_s))
    decay_win = int(round(0.3 / hop_s))
    for a, b in zip(starts.tolist(), ends.tolist()):
        if not (min_len <= b - a <= max_len):
            continue
        peak = float(energy[s + a:s + b].max())
        tail = energy[s + b:s + b + decay_win]
        if tail.size and peak - float(tail[-min(3, tail.size):].mean()) < 3.0:
            continue
        knocks.append([s + a, s + b])
    return knocks


def separate_candidates(feats: FeatureSequence, candidates: list,
                        floor: np.ndarray) -> list:
    hop_s = feats.cfg.hop_s
    margin = max(2, int(round(0.5 / hop_s)))
    events: list[SubEvent] = []
    for s, e in candidates:
        parts = _split_valleys(feats.energy_db, floor, s, e, margin, depth_db=5.0)
        for a, b in parts:
            parent = SubEvent(a, b)
            if len(parts) > 1:
                parent.note = "valley_split"
            knocks = _extract_nested_knocks(feats, a, b, floor, hop_s)
            for ka, kb in knocks:
                parent.contains_overlap = True
                events.append(SubEvent(ka, kb, overlap=True, note="nested_on_sustained"))
            events.append(parent)
    events.sort(key=lambda ev: (ev.start_frame, ev.end_frame))
    return events
