"""参考音色约束的本地确定性声码器。

设计要点：
- 仅依赖 NumPy，逐帧生成“谐波 + 噪声”激励，再做加窗叠加；
- 基频轨迹由参考 f0 中值 + 声调轮廓 + 重音提升构成，清音（声母）帧 f0=0；
- 谐波/噪声能量比由参考 HNR 决定；
- 全部随机数来自以固定 random_seed 播种的 numpy 随机流，同种子同输入逐采样一致；
- 输出 int16 PCM，并返回逐段（逐音素）参数快照。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .voice import VoiceVector

# 五度标调法相对轮廓（1-5），用于在参考基频上叠加声调
TONE_CONTOUR = {
    1: (3.0, 3.0, 3.0),
    2: (2.0, 3.0, 4.5),
    3: (2.5, 1.5, 3.0),
    4: (4.5, 3.0, 1.5),
}


class DeterministicVocoder:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.sample_rate = config["sample_rate"]
        self.frame_length = config["frame_length"]
        self.frame_shift = config["frame_shift"]
        self.seed = config["random_seed"]

    # ------------------------------------------------------------------
    def synthesize(self, timeline: dict[str, Any],
                   prosody: dict[str, Any],
                   voice: VoiceVector) -> tuple[np.ndarray, list[dict[str, Any]], np.ndarray]:
        """返回 (int16 PCM, 逐段快照, 逐帧 f0 轨迹)。"""
        rng = np.random.default_rng(self.seed)
        total_frames = prosody["total_frames"]
        f0_track = np.zeros(total_frames, dtype=np.float64)
        hnr_track = np.zeros(total_frames, dtype=np.float64)
        voiced_track = np.zeros(total_frames, dtype=bool)

        # 停顿帧位置（保持清音零激励）
        phoneme_schedule = timeline["global_schedule"]
        pause_frames = timeline["pause_frames"]

        # 1) 逐帧规划 f0 / HNR / 清音标志
        segment_snapshots: list[dict[str, Any]] = []
        for phoneme in phoneme_schedule:
            start = phoneme["global_start_frame"]
            length = phoneme["frames"]
            end = start + length
            is_voiced = not phoneme["is_initial"]
            f0_segment: list[float] = []
            for offset in range(length):
                frame_index = start + offset
                if is_voiced:
                    ratio = offset / max(1, length - 1)
                    contour = TONE_CONTOUR.get(phoneme["tone"], (3.0, 3.0, 3.0))
                    tone_value = np.interp(ratio, (0.0, 0.5, 1.0), contour)
                    semitone = (tone_value - 3.0) * 1.2
                    if phoneme["stress"]:
                        semitone += 0.8
                    f0 = voice.f0_median * (2.0 ** (semitone / 12.0))
                    f0_track[frame_index] = f0
                    hnr_track[frame_index] = voice.hnr_db
                    voiced_track[frame_index] = True
                    f0_segment.append(f0)
                else:
                    f0_segment.append(0.0)
            segment_snapshots.append({
                "phoneme_index": phoneme["phoneme_index"],
                "hanzi": phoneme["hanzi"],
                "pinyin": phoneme["pinyin"],
                "phoneme": phoneme["initial"] if phoneme["is_initial"] else phoneme["final"],
                "start_frame": start,
                "end_frame": end,
                "frames": length,
                "stress": phoneme["stress"],
                "f0_mean": round(float(np.mean(f0_segment)), 6),
                "hnr_mean": round(float(
                    voice.hnr_db if is_voiced else 0.0
                ), 6),
            })

        # 2) 逐帧生成激励并加窗叠加
        output_length = (total_frames - 1) * self.frame_shift + self.frame_length
        output = np.zeros(output_length, dtype=np.float64)
        window = np.hanning(self.frame_length)
        hnr_linear = 10.0 ** (voice.hnr_db / 10.0)
        harmonic_gain = math.sqrt(hnr_linear / (hnr_linear + 1.0))
        noise_gain = math.sqrt(1.0 / (hnr_linear + 1.0))
        time_axis = np.arange(self.frame_length) / self.sample_rate

        for frame_index in range(total_frames):
            noise = rng.standard_normal(self.frame_length)
            if voiced_track[frame_index]:
                f0 = f0_track[frame_index]
                phase = rng.uniform(0.0, 2 * math.pi)
                harmonic = np.zeros(self.frame_length)
                # 叠加到奈奎斯特频率内的谐波，幅度按 1/k 衰减
                for harmonic_index in range(1, int(self.sample_rate / 2 / f0) + 1):
                    freq = f0 * harmonic_index
                    if freq >= self.sample_rate / 2:
                        break
                    harmonic += (
                        np.sin(2 * math.pi * freq * time_axis + phase * harmonic_index)
                        / harmonic_index
                    )
                harmonic /= max(1.0, np.max(np.abs(harmonic)))
                excitation = harmonic_gain * harmonic + noise_gain * noise
            else:
                excitation = noise
            # 停顿帧能量压低到接近静音但保留可测噪声底
            if frame_index in pause_frames:
                excitation *= 0.02
            position = frame_index * self.frame_shift
            output[position: position + self.frame_length] += excitation * window

        # 3) 归一化到 int16，保留确定性（峰值归一，不引入随机）
        peak = float(np.max(np.abs(output)))
        if peak > 0:
            output = output / peak * 0.9
        pcm = np.round(output * 32767.0).astype(np.int16)
        return pcm, segment_snapshots, f0_track

