"""冲击事件检测：惯导振动峰值检测与画面突变检测。"""
import numpy as np


def detect_vib_events(accel_xyz, sample_rate_hz, start_time_ms,
                      threshold, min_interval_ms):
    """按幅值门限与峰间最小间隔检测振动冲击事件。

    加速度模值先扣除中位数基线（含重力分量），再对超出门限的局部
    极大值按幅值从大到小做最小间隔抑制，保证同一冲击只计一次。
    """
    magnitude = np.sqrt(np.sum(accel_xyz ** 2, axis=1))
    baseline = float(np.median(magnitude))
    excess = magnitude - baseline
    interior = excess[1:-1]
    is_peak = ((interior >= threshold)
               & (interior > excess[:-2])
               & (interior >= excess[2:]))
    candidates = (np.nonzero(is_peak)[0] + 1).tolist()
    min_gap = int(round(min_interval_ms * sample_rate_hz / 1000.0))
    chosen = []
    for idx in sorted(candidates, key=lambda i: (-excess[i], i)):
        if all(abs(idx - kept) >= min_gap for kept in chosen):
            chosen.append(idx)
    chosen.sort()
    events = []
    for seq, idx in enumerate(chosen, start=1):
        events.append({
            "event_id": "A%04d" % seq,
            "sample_idx": int(idx),
            "time_ms": int(start_time_ms
                           + round(idx * 1000.0 / sample_rate_hz)),
            "peak_magnitude": round(float(magnitude[idx]), 6),
        })
    return events


def detect_video_events(brightness, motion, fps, start_time_ms,
                        brightness_diff_threshold, motion_threshold,
                        max_keep_per_run, motion_weight):
    """按亮度差分与运动计数突变检测画面冲击事件。

    相邻帧亮度差分与运动计数同时超阈值判定为突变帧；连续超阈值
    的一段画面只保留强度最高的若干帧，避免同一冲击重复计入。
    """
    n_frames = int(brightness.shape[0])
    diff_b = np.abs(np.diff(brightness))
    flagged = np.zeros(n_frames, dtype=bool)
    flagged[1:] = ((diff_b >= brightness_diff_threshold)
                   & (motion[1:] >= motion_threshold))
    strength = np.zeros(n_frames, dtype=np.float64)
    strength[1:] = diff_b + motion_weight * motion[1:].astype(np.float64)
    events = []
    frame = 0
    while frame < n_frames:
        if not flagged[frame]:
            frame += 1
            continue
        run = [frame]
        frame += 1
        while frame < n_frames and flagged[frame]:
            run.append(frame)
            frame += 1
        kept = sorted(run, key=lambda f: (-strength[f], f))[:max_keep_per_run]
        for f in sorted(kept):
            events.append({
                "frame_idx": int(f),
                "time_ms": int(start_time_ms + round(f * 1000.0 / fps)),
                "diff_strength": round(float(strength[f]), 6),
            })
    for seq, event in enumerate(events, start=1):
        event["event_id"] = "V%04d" % seq
    return events
