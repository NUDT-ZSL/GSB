"""Small PCM/WAV helpers with strict format checks."""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np


class AudioFormatError(ValueError):
    pass


@dataclass(frozen=True)
class PcmRecording:
    samples: np.ndarray
    sample_rate: int
    channels: int
    sample_width_bytes: int
    frame_count: int


def read_pcm16_wav(path: Path) -> PcmRecording:
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            frame_count = handle.getnframes()
            raw = handle.readframes(frame_count)
    except (OSError, wave.Error) as exc:
        raise AudioFormatError(f"无法读取 WAV {path}: {exc}") from exc
    if sample_width != 2:
        raise AudioFormatError(
            f"{path} 采样位宽为 {sample_width * 8} bit，要求 PCM 16 bit"
        )
    if channels != 1:
        raise AudioFormatError(f"{path} 为 {channels} 声道，要求单声道")
    if sample_rate <= 0:
        raise AudioFormatError(f"{path} 采样率非法: {sample_rate}")
    if len(raw) % 2:
        raise AudioFormatError(f"{path} PCM 字节数不是 16-bit 对齐")
    samples = np.frombuffer(raw, dtype="<i2")
    if samples.size != frame_count:
        raise AudioFormatError(
            f"{path} 帧数声明 {frame_count}，实际 {samples.size}"
        )
    return PcmRecording(
        samples=samples.astype(np.int16, copy=False),
        sample_rate=sample_rate,
        channels=channels,
        sample_width_bytes=sample_width,
        frame_count=frame_count,
    )


def samples_to_float(samples: np.ndarray) -> np.ndarray:
    return samples.astype(np.float64) / 32768.0

