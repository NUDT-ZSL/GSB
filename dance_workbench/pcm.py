from __future__ import annotations

from pathlib import Path

import numpy as np


def write_pcm_s16le(path: str | Path, samples: np.ndarray) -> Path:
    """把 float 波形（约 [-1,1]）写成 16-bit 小端单声道 PCM。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = np.round(clipped * 32767.0).astype("<i2")
    pcm.tofile(path)
    return path


def read_pcm_s16le(path: str | Path) -> np.ndarray:
    """读取 16-bit 小端单声道 PCM，返回 float64 波形。"""
    raw = np.fromfile(str(path), dtype="<i2")
    return raw.astype(np.float64) / 32768.0


def render_music_track(
    sample_rate_hz: int,
    duration_ms: int,
    start_offset_ms: int,
    beat_period_ms: int,
    beat_phase_ms: int,
    beat_index_by_time: dict[int, int],
    rng: np.random.Generator,
    audio_cfg: dict,
) -> np.ndarray:
    """按统一时间基合成某机位同期音频。

    同一首音乐在各机位上由同一套节拍/音符事件渲染；机位之间只有起录偏移
    不同与各自独立的低电平房间噪声，因此波形互相关峰对应真实起录偏移。
    """
    total_samples = int(round(duration_ms * sample_rate_hz / 1000.0))
    track = np.zeros(total_samples, dtype=np.float64)

    kick_gain = float(audio_cfg.get("kick_gain", 0.85))
    note_gain = float(audio_cfg.get("note_gain", 0.14))
    noise_gain = float(audio_cfg.get("noise_gain", 0.006))

    beat_times = sorted(beat_index_by_time.keys())
    for beat_time_ms in beat_times:
        local_sample = int(round((beat_time_ms - start_offset_ms) * sample_rate_hz / 1000.0))
        if local_sample < 0 or local_sample >= total_samples:
            continue
        beat_index = beat_index_by_time[beat_time_ms]

        kick_len = int(0.16 * sample_rate_hz)
        kick_t = np.arange(kick_len, dtype=np.float64) / sample_rate_hz
        kick = np.sin(2.0 * np.pi * 118.0 * kick_t) * np.exp(-kick_t * 20.0) * kick_gain
        end = min(kick_len, total_samples - local_sample)
        track[local_sample:local_sample + end] += kick[:end]

        note_len = int(beat_period_ms / 1000.0 * sample_rate_hz * 0.95)
        note_t = np.arange(note_len, dtype=np.float64) / sample_rate_hz
        scale = (0, 3, 5, 7, 10, 12, 15)
        midi = 60 + scale[beat_index % len(scale)] + (12 if (beat_index // 8) % 2 else 0)
        freq = 440.0 * 2.0 ** ((midi - 69) / 12.0)
        envelope = np.exp(-note_t * 3.2) * (1.0 - np.exp(-note_t * 120.0))
        note = (
            np.sin(2.0 * np.pi * freq * note_t)
            + 0.35 * np.sin(2.0 * np.pi * 2.0 * freq * note_t)
            + 0.12 * np.sin(2.0 * np.pi * 3.0 * freq * note_t)
        ) * envelope * note_gain
        end = min(note_len, total_samples - local_sample)
        track[local_sample:local_sample + end] += note[:end]

    noise = rng.normal(0.0, noise_gain, size=total_samples).astype(np.float64)
    track += noise

    peak = float(np.max(np.abs(track))) if total_samples else 0.0
    target = float(audio_cfg.get("peak_target", 0.92))
    if peak > 0:
        track *= target / peak
    return track
