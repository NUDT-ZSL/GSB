"""语音活动检测：固定帧移的短时能量 + 过零率。

关键约束：静音段只作为语音段之间的分隔，不会被切成独立的说话人段；
短于阈值的停顿通过状态机并入同一段，避免把一句话切碎。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import (
    ENERGY_NOISE_FLOOR,
    FRAME_HOP_MS,
    MIN_SILENCE_MS,
    MIN_SPEECH_MS,
    SAMPLE_RATE,
    VAD_PAD_MS,
    ZCR_LIMIT,
    frame_len,
    hop_len,
)


@dataclass
class VadSegment:
    start: float          # 秒
    end: float            # 秒
    start_sample: int
    end_sample: int

    @property
    def duration(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict:
        return {"start": round(self.start, 3), "end": round(self.end, 3)}


def frame_signal(samples: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """加汉明窗分帧，返回帧矩阵与每帧起始采样下标。"""
    win = frame_len()
    hop = hop_len()
    if samples.shape[0] < win:
        pad = np.zeros(win - samples.shape[0], dtype=samples.dtype)
        samples = np.concatenate([samples, pad])
    starts = np.arange(0, samples.shape[0] - win + 1, hop)
    window = np.hamming(win)
    frames = np.stack([samples[s : s + win] * window for s in starts])
    return frames, starts


def frame_energy_and_zcr(frames: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    energy = np.mean(frames.astype(np.float64) ** 2, axis=1)
    signs = np.sign(frames)
    zcr = np.mean((signs[:, 1:] * signs[:, :-1]) < 0, axis=1)
    return energy, zcr


def detect_voiced_frames(energy: np.ndarray, zcr: np.ndarray) -> np.ndarray:
    """能量高于底噪且过零率未超标的帧判为语音帧。"""
    return (energy > ENERGY_NOISE_FLOOR) & (zcr < ZCR_LIMIT)


def _frames_to_segments(
    voiced: np.ndarray, frame_starts: np.ndarray, win: int, hop: int
) -> list[VadSegment]:
    """把布尔语音帧序列合并为语音段。

    - 短静音（< MIN_SILENCE_MS）不切断语音段；
    - 短语音脉冲（< MIN_SPEECH_MS）并入相邻语音段，不单独成段。
    """
    min_sil_frames = max(1, int(MIN_SILENCE_MS / FRAME_HOP_MS))
    min_spe_frames = max(1, int(MIN_SPEECH_MS / FRAME_HOP_MS))

    # 第一步：填掉短静音洞
    filled = voiced.copy()
    idx = 0
    total = filled.shape[0]
    while idx < total:
        if not filled[idx]:
            gap_end = idx
            while gap_end < total and not filled[gap_end]:
                gap_end += 1
            gap_len = gap_end - idx
            has_speech_both_sides = idx > 0 and gap_end < total
            if has_speech_both_sides and gap_len < min_sil_frames:
                filled[idx:gap_end] = True
            idx = gap_end
        else:
            idx += 1

    # 第二步：提取连续语音段，丢弃过短脉冲
    raw_segments: list[tuple[int, int]] = []
    idx = 0
    while idx < total:
        if filled[idx]:
            end = idx
            while end < total and filled[end]:
                end += 1
            if end - idx >= min_spe_frames:
                raw_segments.append((idx, end))
            idx = end
        else:
            idx += 1

    pad = int(VAD_PAD_MS / FRAME_HOP_MS)
    segments: list[VadSegment] = []
    for seg_idx, (a, b) in enumerate(raw_segments):
        start_frame = max(0, a - pad)
        end_frame = min(total, b + pad)
        start_sample = int(frame_starts[start_frame])
        end_sample = int(frame_starts[min(end_frame, total - 1)]) + win
        # 与上一段补偿重叠时收紧到边界，避免段重叠
        if segments and start_sample <= segments[-1].end_sample:
            start_sample = segments[-1].end_sample
        segments.append(
            VadSegment(
                start=start_sample / SAMPLE_RATE,
                end=end_sample / SAMPLE_RATE,
                start_sample=start_sample,
                end_sample=end_sample,
            )
        )
    return segments


def run_vad(samples: np.ndarray) -> tuple[list[VadSegment], np.ndarray, np.ndarray]:
    """对整段波形执行 VAD，返回语音段、逐帧能量与逐帧语音标记。"""
    frames, starts = frame_signal(samples)
    energy, zcr = frame_energy_and_zcr(frames)
    voiced = detect_voiced_frames(energy, zcr)
    segments = _frames_to_segments(voiced, starts, frame_len(), hop_len())
    return segments, energy, voiced


def frame_labels_from_segments(
    frame_starts: np.ndarray, segments: list[VadSegment], win: int
) -> np.ndarray:
    """根据语音段生成逐帧归属：-1 表示静音，否则为段下标。"""
    labels = np.full(frame_starts.shape[0], -1, dtype=np.int32)
    for seg_idx, seg in enumerate(segments):
        centers = (frame_starts + win // 2) / SAMPLE_RATE
        mask = (centers >= seg.start) & (centers < seg.end)
        labels[mask] = seg_idx
    return labels
