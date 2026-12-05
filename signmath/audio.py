"""纯 NumPy 本地合成口播样音并按逐帧四声道增益渲染整数 PCM WAV。

不依赖任何外部音频文件或网络服务：每个口播事件合成确定性的谐波语音样音
（基频 + 谐波叠层 + 轻颤音 + 确定性气息噪声），发声强度与包络由增益曲线承载。
"""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config


def synthesize_event_waveform(event: dict[str, Any], sr: int) -> np.ndarray:
    """合成单个口播事件的归一化谐波样音（不含强度包络，包络在增益曲线中）。"""
    duration = float(event["duration_s"]) + 0.12
    sample_count = int(round(duration * sr))
    time_axis = np.arange(sample_count, dtype=np.float64) / sr
    f0 = float(event["f0_hz"])
    phase = float(event["phase"])

    signal = np.zeros(sample_count, dtype=np.float64)
    for harmonic in range(1, 9):
        amplitude = 1.0 / harmonic
        signal += amplitude * np.sin(
            2.0 * np.pi * f0 * harmonic * time_axis + phase * harmonic
        )
    signal = np.tanh(signal * 0.75)
    signal *= 1.0 + 0.06 * np.sin(2.0 * np.pi * 5.2 * time_axis + phase)

    rng = np.random.default_rng(seed=int(round(f0 * 1000)) + int(float(event["phase"]) * 1000))
    signal += rng.standard_normal(sample_count) * 0.012
    peak = float(np.max(np.abs(signal)))
    if peak > 0:
        signal /= peak
    return signal.astype(np.float64)


def build_object_track(object_record: dict[str, Any], total_samples: int, sr: int) -> np.ndarray:
    """把一个声源对象的全部口播事件按发声时刻铺到整条时间轴上。"""
    track = np.zeros(total_samples, dtype=np.float64)
    for event in object_record["intensity_map"]["events"]:
        waveform = synthesize_event_waveform(event, sr)
        start = int(round(float(event["onset_s"]) * sr))
        end = min(total_samples, start + waveform.shape[0])
        if end > start:
            track[start:end] += waveform[: end - start]
    return track


def render_quad_pcm(sample, objects: list[dict[str, Any]], spatial: dict[str, Any],
                    cfg: Config, wav_path: Path | str) -> dict[str, Any]:
    """按 ``(T, S, 4)`` 增益曲线渲染四声道 16-bit PCM WAV。"""
    wav_path = Path(wav_path)
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    sr = cfg.audio_sr
    total_samples = int(round(cfg.duration_s * sr))
    audio_time = np.arange(total_samples, dtype=np.float64) / sr
    frame_time = spatial["frame_indices"].astype(np.float64) / cfg.fps

    mix = np.zeros((total_samples, cfg.n_channels), dtype=np.float64)
    for obj_index, object_record in enumerate(objects):
        track = build_object_track(object_record, total_samples, sr)
        for channel in range(cfg.n_channels):
            gain_audio = np.interp(
                audio_time, frame_time, spatial["gains"][:, obj_index, channel]
            )
            mix[:, channel] += track * gain_audio

    peak_before = float(np.max(np.abs(mix))) if mix.size else 0.0
    normalize_gain = 1.0
    if peak_before > 0.97:
        normalize_gain = 0.97 / peak_before
        mix *= normalize_gain
    elif peak_before == 0.0:
        normalize_gain = 1.0

    pcm = np.clip(np.rint(mix * 32767.0), -32768, 32767).astype("<i2")
    interleaved = np.ascontiguousarray(pcm).reshape(-1)
    with wave.open(str(wav_path), "wb") as writer:
        writer.setnchannels(cfg.n_channels)
        writer.setsampwidth(2)
        writer.setframerate(sr)
        writer.writeframes(interleaved.tobytes())

    return {
        "path": str(wav_path),
        "sample_rate_hz": sr,
        "channels": cfg.n_channels,
        "sample_width_bytes": 2,
        "total_samples_per_channel": total_samples,
        "duration_s": round(total_samples / sr, 6),
        "peak_before_normalize": peak_before,
        "normalize_gain": normalize_gain,
        "encoding": "signed 16-bit little-endian PCM (WAV)",
    }


def read_wav_info(wav_path: Path | str) -> dict[str, Any]:
    """读回 WAV 头并统计整数 PCM 峰值，供验收核对。"""
    with wave.open(str(wav_path), "rb") as reader:
        channels = reader.getnchannels()
        sample_width = reader.getsampwidth()
        frame_rate = reader.getframerate()
        frame_count = reader.getnframes()
        raw = reader.readframes(frame_count)
    pcm = np.frombuffer(raw, dtype="<i2")
    return {
        "channels": channels,
        "sample_width_bytes": sample_width,
        "sample_rate_hz": frame_rate,
        "frame_count": frame_count,
        "pcm_sample_count": int(pcm.size),
        "max_abs_int16": int(np.max(np.abs(pcm))) if pcm.size else 0,
    }
