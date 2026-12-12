"""逐字时间轴对齐：能量/VAD 分段 + 单调动态规划把 N 个字位落到录音时间轴。

对齐器只使用波形与字数、停顿标记，不读取生成器时间轴真值。
每个字位都会返回一条对齐结果；无法可靠对齐的字位 ``aligned=False``，
由上层写入不可判定清单，绝不静默丢弃。
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Optional

import numpy as np

from .phonology import SR


@dataclass
class CharAlignment:
    pos: int
    aligned: bool
    start: float
    end: float
    confidence: float
    segment_index: int = -1
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def energy_envelope(x: np.ndarray, sr: int = SR, win: float = 0.02,
                    hop: float = 0.01) -> tuple[np.ndarray, np.ndarray]:
    w = max(1, int(round(win * sr)))
    h = max(1, int(round(hop * sr)))
    if len(x) < w:
        return np.array([float(np.sqrt(np.mean(x ** 2)))]), np.array([0.0])
    n_frames = 1 + (len(x) - w) // h
    idx = np.arange(n_frames)[:, None] * h + np.arange(w)[None, :]
    frames = x[idx]
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    times = (np.arange(n_frames) * h + w / 2) / sr
    kernel = np.ones(3) / 3.0
    rms_s = np.convolve(rms, kernel, mode="same")
    return rms_s.astype(np.float32), times.astype(np.float32)


def detect_segments(x: np.ndarray, sr: int = SR) -> list[tuple[float, float, float]]:
    """返回候选有声段 [(start,end,peak_rms)]。"""
    rms, times = energy_envelope(x, sr)
    if len(rms) == 0:
        return []
    floor = float(np.percentile(rms, 12))
    thr = max(floor * 3.2, 0.010)
    voiced = rms > thr
    # 合并 < 25ms 的间隙（音节内部波动）；真实字间间隙通常 >= 50ms
    min_gap_frames = max(1, int(0.025 / 0.01))
    idx = np.where(voiced)[0]
    if len(idx) == 0:
        return []
    runs: list[list[int]] = [[idx[0]]]
    for k in idx[1:]:
        if k - runs[-1][-1] <= min_gap_frames:
            runs[-1].append(k)
        else:
            runs.append([k])
    segments: list[tuple[float, float, float]] = []
    min_dur = 0.05
    for run in runs:
        a, b = run[0], run[-1]
        start = float(times[a] - 0.01)
        end = float(times[b] + 0.02)
        dur = end - start
        peak = float(np.max(rms[run]))
        if dur < min_dur and peak < 0.05:
            continue
        segments.append((max(0.0, start), min(len(x) / sr, end), peak))
    segments = _split_merged_by_onsets(x, sr, segments, rms, times)
    return segments


def _split_merged_by_onsets(x: np.ndarray, sr: int,
                            segments: list[tuple[float, float, float]],
                            rms: np.ndarray, times: np.ndarray
                            ) -> list[tuple[float, float, float]]:
    """对过长或含多个起音峰的段，按起音点切分为单字段。"""
    if len(rms) < 4:
        return segments
    onset = np.maximum(0.0, np.diff(rms, prepend=rms[0]))
    onset = np.convolve(onset, np.ones(3) / 3.0, mode="same")
    out: list[tuple[float, float, float]] = []
    for start, end, peak in segments:
        dur = end - start
        if dur < 0.42:
            out.append((start, end, peak))
            continue
        m = (times >= start) & (times <= end)
        tt = times[m]
        oo = onset[m]
        if len(oo) < 4:
            out.append((start, end, peak))
            continue
        o_thr = max(float(np.percentile(oo, 70)) * 1.1, float(oo.max()) * 0.25, 0.01)
        peaks: list[float] = []
        for k in range(2, len(oo) - 2):
            if oo[k] >= o_thr and oo[k] == np.max(oo[k - 2:k + 3]):
                if not peaks or tt[k] - peaks[-1] >= 0.09:
                    peaks.append(float(tt[k]))
        # 段内中部的起音点即为字间边界（合并的两个短字通常只有一个内部起音）
        peaks = [p for p in peaks if start + 0.08 < p < end - 0.04]
        if not peaks:
            out.append((start, end, peak))
            continue
        bounds = [start] + peaks + [end]
        for j in range(len(bounds) - 1):
            s, e = bounds[j], bounds[j + 1]
            mm = (times >= s) & (times <= e)
            pk = float(np.max(rms[mm])) if np.any(mm) else peak
            out.append((s, e, pk))
    out.sort(key=lambda s: s[0])
    return out


def _segment_quality(seg: tuple[float, float, float]) -> float:
    start, end, peak = seg
    dur = end - start
    # 音节时长合理区间 0.08–1.2s；过短可能是噪声起音，过长可能是合并段
    dur_score = 1.0 if 0.10 <= dur <= 0.9 else max(0.0, 1.0 - abs(dur - 0.35) / 0.9)
    peak_score = min(1.0, peak / 0.12)
    return float(0.6 * dur_score + 0.4 * peak_score)


def align_chars(x: np.ndarray, n_chars: int, sr: int = SR,
                pause_after: Optional[set[int]] = None,
                boundary: Optional[str] = None) -> list[CharAlignment]:
    pause_after = pause_after or set()
    segments = detect_segments(x, sr)
    total_dur = len(x) / sr
    result: list[CharAlignment] = []

    if n_chars == 0:
        return result

    # 单字词条：整条只有一个字，取能量最强的长有声段（跳过开头/结尾静音）
    if n_chars == 1:
        if segments:
            seg = max(segments, key=lambda s: s[2] * min(1.0, (s[1] - s[0]) / 0.15))
            conf = _segment_quality(seg)
            ok = (seg[1] - seg[0]) >= 0.08 and seg[2] > 0.02
            result.append(CharAlignment(0, ok, seg[0], seg[1], conf if ok else 0.2,
                                        segments.index(seg), "" if ok else "single_char_no_voiced_segment"))
        else:
            result.append(CharAlignment(0, False, 0.0, min(total_dur, 1.0), 0.0, reason="no_segment"))
        return result

    m = len(segments)
    assignment: dict[int, int] = {}

    if m == n_chars:
        assignment = {i: i for i in range(n_chars)}
    elif m > n_chars:
        # DP 选 n_chars 个单调段：代价=段质量差 + 与期望节奏的偏差
        assignment = _dp_select(segments, n_chars)
    elif m > 0:
        # 段数少于字数：把较长段按字数顺序切分（罕见，run-on 边界可能发生）
        assignment = _split_segments(segments, n_chars)
    else:
        for i in range(n_chars):
            result.append(CharAlignment(i, False, 0.0, 0.0, 0.0, reason="no_segment"))
        return result

    rms, times = energy_envelope(x, sr)
    for i in range(n_chars):
        j = assignment.get(i, -1)
        if j < 0 or j >= m:
            result.append(CharAlignment(i, False, 0.0, 0.0, 0.0, reason="unassigned"))
            continue
        start, end, peak = segments[j]
        # 区间内有声帧比例
        a_f = int(np.searchsorted(times, start))
        b_f = int(np.searchsorted(times, end))
        window = rms[a_f:b_f] if b_f > a_f else rms
        thr = max(float(np.percentile(rms, 12)) * 3.2, 0.010)
        voiced_ratio = float(np.mean(window > thr)) if len(window) else 0.0
        dur = end - start
        conf = _segment_quality(segments[j]) * (0.5 + 0.5 * voiced_ratio)
        ok = dur >= 0.06 and peak > 0.018 and voiced_ratio >= 0.45
        reason = "" if ok else f"weak_voicing vr={voiced_ratio:.2f} dur={dur:.2f}"
        result.append(CharAlignment(i, ok, round(start, 4), round(end, 4),
                                    round(float(conf), 4), j, reason))
    return result


def _dp_select(segments: list[tuple[float, float, float]], n: int) -> dict[int, int]:
    """在 m>=n 个段中单调挑选 n 个，最小化代价。"""
    m = len(segments)
    qual = [_segment_quality(s) for s in segments]
    # dp[i][j]：已分配前 i 个字、第 i 个字使用段 j 的最小代价
    INF = 1e9
    dp = np.full((n + 1, m), INF, dtype=np.float64)
    parent = np.full((n + 1, m), -1, dtype=np.int32)
    for j in range(m):
        dp[1, j] = 1.0 - qual[j]
    for i in range(2, n + 1):
        for j in range(i - 1, m):
            best = INF
            best_k = -1
            for k in range(i - 2, j):
                if dp[i - 1, k] < best:
                    best = dp[i - 1, k]
                    best_k = k
            if best_k >= 0:
                dp[i, j] = best + (1.0 - qual[j])
                parent[i, j] = best_k
    j_end = int(np.argmin(dp[n]))
    if dp[n, j_end] >= INF:
        return {i: min(i, m - 1) for i in range(n)}
    assignment: dict[int, int] = {}
    j = j_end
    for i in range(n, 0, -1):
        assignment[i - 1] = j
        j = int(parent[i, j])
    return assignment


def _split_segments(segments: list[tuple[float, float, float]], n: int) -> dict[int, int]:
    """m<n 时按段时长权重把字位分配到段（每段至少一个字）。"""
    m = len(segments)
    durs = np.array([max(0.05, s[1] - s[0]) for s in segments])
    weights = durs / durs.sum()
    counts = np.maximum(1, np.floor(weights * n).astype(int))
    while counts.sum() < n:
        k = int(np.argmax(weights - counts / n))
        counts[k] += 1
    while counts.sum() > n and counts.min() > 1:
        k = int(np.argmax(counts))
        counts[k] -= 1
    assignment: dict[int, int] = {}
    pos = 0
    for j, c in enumerate(counts):
        for _ in range(int(c)):
            if pos < n:
                assignment[pos] = j
            pos += 1
    return assignment
