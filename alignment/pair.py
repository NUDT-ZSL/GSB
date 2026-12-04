"""振动事件与画面事件的粗对齐与唯一配对。"""
import numpy as np

REASON_NO_CANDIDATE = "no_candidate_in_window"
REASON_OCCUPIED = "candidate_occupied"


def estimate_coarse_offset(vib_times_ms, vid_times_ms, search_ms, bin_ms):
    """用事件时间差直方图估计两路时钟的粗偏移（取计数最多的 bin 中心）。"""
    vib = np.asarray(vib_times_ms, dtype=np.float64)
    vid = np.asarray(vid_times_ms, dtype=np.float64)
    diffs = (vib[:, None] - vid[None, :]).ravel()
    diffs = diffs[np.abs(diffs) <= search_ms]
    if diffs.size == 0:
        return 0.0
    edges = np.arange(-search_ms, search_ms + bin_ms, bin_ms,
                      dtype=np.float64)
    hist, edges = np.histogram(diffs, bins=edges)
    top = int(np.argmax(hist))
    return float(0.5 * (edges[top] + edges[top + 1]))


def pair_events(vib_events, video_events, coarse_offset_ms, window_ms,
                weight_peak, weight_diff):
    """为每个振动事件在候选窗口内寻找唯一的画面事件配对。

    候选按时间距离升序、距离相同再按峰值与差分强度的加权和降序
    排列，贪心占用，保证每个事件至多参与一次配对。
    返回 (pairs, unmatched_vib, unmatched_video)。
    """
    max_peak = max((e["peak_magnitude"] for e in vib_events), default=1.0)
    max_strength = max((e["diff_strength"] for e in video_events),
                       default=1.0)
    max_peak = max_peak or 1.0
    max_strength = max_strength or 1.0
    candidates = []
    in_window_vib = [False] * len(vib_events)
    in_window_vid = [False] * len(video_events)
    for vi, vib in enumerate(vib_events):
        corrected = vib["time_ms"] - coarse_offset_ms
        for wi, vid in enumerate(video_events):
            dist = corrected - vid["time_ms"]
            if abs(dist) <= window_ms:
                in_window_vib[vi] = True
                in_window_vid[wi] = True
                score = (weight_peak * vib["peak_magnitude"] / max_peak
                         + weight_diff * vid["diff_strength"] / max_strength)
                candidates.append((abs(dist), -score, vi, wi))
    candidates.sort()
    used_vib = set()
    used_vid = set()
    pairs = []
    for dist, neg_score, vi, wi in candidates:
        if vi in used_vib or wi in used_vid:
            continue
        used_vib.add(vi)
        used_vid.add(wi)
        pairs.append({
            "vib_event_id": vib_events[vi]["event_id"],
            "video_event_id": video_events[wi]["event_id"],
            "vib_time_ms": vib_events[vi]["time_ms"],
            "video_time_ms": video_events[wi]["time_ms"],
            "observation_ms": (vib_events[vi]["time_ms"]
                               - video_events[wi]["time_ms"]),
            "distance_ms": int(round(dist)),
            "score": round(-neg_score, 6),
        })
    pairs.sort(key=lambda p: (p["vib_time_ms"], p["video_time_ms"]))
    for seq, pair in enumerate(pairs, start=1):
        pair["pair_id"] = "P%04d" % seq
    unmatched_vib = []
    for vi, event in enumerate(vib_events):
        if vi not in used_vib:
            reason = (REASON_OCCUPIED if in_window_vib[vi]
                      else REASON_NO_CANDIDATE)
            unmatched_vib.append(dict(event, reason=reason))
    unmatched_video = []
    for wi, event in enumerate(video_events):
        if wi not in used_vid:
            reason = (REASON_OCCUPIED if in_window_vid[wi]
                      else REASON_NO_CANDIDATE)
            unmatched_video.append(dict(event, reason=reason))
    return pairs, unmatched_vib, unmatched_video
