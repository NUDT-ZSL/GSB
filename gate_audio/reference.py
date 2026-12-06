"""独立参考边界检测器。

采用与主流程不同的门限策略（全局中位数 + MAD 单门限 + 形态学
闭/开运算），使用相同帧参数，与主结果逐事件比对起止偏差。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .features import FeatureSequence

DEV_TOLERANCE_S = 0.5


@dataclass
class ReferenceEvent:
    start_frame: int
    end_frame: int
    start_s: float
    end_s: float


def _close(mask: np.ndarray, k: int) -> np.ndarray:
    if k <= 1:
        return mask
    kernel = np.ones(k, dtype=np.int8)
    closed = np.convolve(mask.astype(np.int8), kernel, mode="same") > 0
    out = mask.copy()
    idx = np.flatnonzero(closed & ~mask)
    for i in idx:
        lo, hi = max(0, i - k), min(mask.shape[0], i + k + 1)
        if mask[lo:i].any() and mask[i + 1:hi].any():
            out[i] = True
    return out


def _open(mask: np.ndarray, min_len: int) -> np.ndarray:
    edges = np.diff(mask.astype(np.int8), prepend=0, append=0)
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    out = np.zeros_like(mask)
    for s, e in zip(starts.tolist(), ends.tolist()):
        if e - s >= min_len:
            out[s:e] = True
    return out


def detect_reference(feats: FeatureSequence, mad_k: float = 3.0,
                     close_gap_s: float = 0.1, min_dur_s: float = 0.08) -> list:
    energy = feats.energy_db
    hop_s = feats.cfg.hop_s
    median = np.median(energy)
    mad = np.median(np.abs(energy - median)) + 1e-9
    mask = energy > median + mad_k * mad
    mask = _close(mask, max(1, int(round(close_gap_s / hop_s))))
    mask = _open(mask, max(1, int(round(min_dur_s / hop_s))))
    edges = np.diff(mask.astype(np.int8), prepend=0, append=0)
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    events = []
    for s, e in zip(starts.tolist(), ends.tolist()):
        events.append(ReferenceEvent(
            start_frame=s, end_frame=e,
            start_s=feats.sample_of_frame(s) / feats.cfg.sample_rate,
            end_s=feats.sample_of_frame(e) / feats.cfg.sample_rate))
    return events


def compare_with_main(ref_events: list, main_events: list,
                      tolerance_s: float = DEV_TOLERANCE_S) -> dict:
    pairs, unmatched_ref = [], []
    used = set()
    for ref in ref_events:
        best, best_iou = None, 0.0
        for i, ev in enumerate(main_events):
            if i in used:
                continue
            inter = max(0.0, min(ref.end_s, ev.end_s) - max(ref.start_s, ev.start_s))
            union = max(ref.end_s, ev.end_s) - min(ref.start_s, ev.start_s)
            iou = inter / union if union > 0 else 0.0
            if iou > best_iou:
                best, best_iou = (i, ev), iou
        if best is not None and best_iou > 0.05:
            used.add(best[0])
            pairs.append({
                "ref_start_s": ref.start_s, "ref_end_s": ref.end_s,
                "main_start_s": best[1].start_s, "main_end_s": best[1].end_s,
                "start_dev_s": best[1].start_s - ref.start_s,
                "end_dev_s": best[1].end_s - ref.end_s,
            })
        else:
            unmatched_ref.append({"start_s": ref.start_s, "end_s": ref.end_s})
    devs = np.array([[p["start_dev_s"], p["end_dev_s"]] for p in pairs]) if pairs \
        else np.zeros((0, 2))
    abs_dev = np.abs(devs).max(axis=1) if pairs else np.array([])
    outliers = [dict(p, max_abs_dev_s=float(max(abs(p["start_dev_s"]), abs(p["end_dev_s"]))))
                for p in pairs
                if max(abs(p["start_dev_s"]), abs(p["end_dev_s"])) > tolerance_s]
    stats = {
        "num_pairs": len(pairs),
        "num_unmatched_reference": len(unmatched_ref),
        "unmatched_reference": unmatched_ref,
        "num_unmatched_main": len(main_events) - len(used),
        "start_dev_mean_s": float(np.mean(devs[:, 0])) if pairs else None,
        "start_dev_std_s": float(np.std(devs[:, 0])) if pairs else None,
        "end_dev_mean_s": float(np.mean(devs[:, 1])) if pairs else None,
        "end_dev_std_s": float(np.std(devs[:, 1])) if pairs else None,
        "max_abs_dev_s": float(abs_dev.max()) if pairs else None,
        "out_of_tolerance": outliers,
        "tolerance_s": tolerance_s,
        "pairs": pairs,
    }
    return stats
