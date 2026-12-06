"""事件边界细化：能量爬升前沿 + 频谱平稳度拐点，将边界收缩至秒级以内。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .features import FeatureSequence
from .separate import SubEvent


@dataclass
class RefinedEvent:
    sub: SubEvent
    start_frame: int
    end_frame: int
    start_sample: int
    end_sample: int
    start_s: float
    end_s: float
    shrink_start_s: float   # 相对候选边界的收缩量（秒）
    shrink_end_s: float


def _median_filter(x: np.ndarray, k: int) -> np.ndarray:
    k = max(1, k) | 1
    pad = k // 2
    padded = np.pad(x, pad, mode="edge")
    return np.median(sliding_window_view(padded, k), axis=1)


def _mean_filter(x: np.ndarray, k: int) -> np.ndarray:
    k = max(1, k)
    return np.convolve(x, np.ones(k) / k, mode="same")


def _cross_inward(env: np.ndarray, base: float, peak: int,
                  min_margin_db: float = 2.0) -> tuple:
    peak_level = env[peak]
    thresh = base + max(min_margin_db, 0.15 * (peak_level - base))
    s = peak
    while s > 0 and env[s - 1] > thresh:
        s -= 1
    e = peak
    n = env.shape[0]
    while e < n - 1 and env[e + 1] > thresh:
        e += 1
    return s, e


def refine_event(feats: FeatureSequence, sub: SubEvent,
                 floor_db: np.ndarray) -> RefinedEvent:
    hop_s = feats.cfg.hop_s
    s, e = sub.start_frame, sub.end_frame
    if sub.contains_overlap:
        wide = max(3, int(round(0.4 / hop_s)))
        env_full = _median_filter(feats.energy_db, wide)
    elif sub.overlap:
        env_full = feats.energy_db
    else:
        env_full = _mean_filter(feats.energy_db, 5)
    if sub.overlap:
        pad = max(2, int(round(0.1 / hop_s)))
        s = max(0, s - pad)
        e = min(feats.n_frames, e + pad)
    env = env_full[s:e]
    if env.size == 0:
        env = feats.energy_db[s:e]
    peak = int(np.argmax(env))
    if sub.overlap:
        wide = max(3, int(round(0.4 / hop_s)))
        base = float(_median_filter(feats.energy_db, wide)[s:e][peak])
    else:
        base = float(floor_db[s:e][peak])
    rs, re = _cross_inward(env, base, peak,
                           min_margin_db=1.0 if sub.overlap else 2.0)
    new_s, new_e = s + rs, s + re
    new_s = max(sub.start_frame if not sub.overlap else s, min(new_s, new_e - 1))
    new_e = min(sub.end_frame if not sub.overlap else e, max(new_e, new_s + 1))
    start_sample = feats.sample_of_frame(new_s)
    end_sample = feats.sample_of_frame(new_e)
    return RefinedEvent(
        sub=sub,
        start_frame=new_s,
        end_frame=new_e,
        start_sample=start_sample,
        end_sample=end_sample,
        start_s=start_sample / feats.cfg.sample_rate,
        end_s=end_sample / feats.cfg.sample_rate,
        shrink_start_s=(new_s - s) * hop_s,
        shrink_end_s=(e - new_e) * hop_s,
    )


def refine_all(feats: FeatureSequence, subs: list, floor_db: np.ndarray) -> list:
    return [refine_event(feats, sub, floor_db) for sub in subs]
