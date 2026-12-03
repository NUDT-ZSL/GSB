"""WAV input and deterministic WAV output without external audio libraries."""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import numpy as np

from .errors import BusinessError


def read_wav_mono(path: Path) -> tuple[np.ndarray, int]:
    """Read a PCM WAV file and return (mono float64 samples, sample rate)."""

    if not path.exists():
        raise BusinessError("GDA-E005", f"录音文件不存在: {path}")
    try:
        with wave.open(str(path), "rb") as wav:
            channels = wav.getnchannels()
            sample_rate = wav.getframerate()
            sample_width = wav.getsampwidth()
            frame_count = wav.getnframes()
            compression = wav.getcomptype()
            raw = wav.readframes(frame_count)
    except (wave.Error, OSError, EOFError) as exc:
        raise BusinessError("GDA-E005", f"无法读取 WAV 文件 {path}: {exc}") from exc

    if channels != 1:
        raise BusinessError(
            "GDA-E005", f"录音必须为单声道，实际为 {channels} 声道: {path}"
        )
    if compression != "NONE":
        raise BusinessError(
            "GDA-E005", f"仅支持未压缩 PCM WAV，实际压缩类型为 {compression}: {path}"
        )

    if sample_width == 1:
        samples = np.frombuffer(raw, dtype=np.uint8).astype(np.float64)
        samples = (samples - 128.0) / 128.0
    elif sample_width == 2:
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sample_width == 3:
        byte_values = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        ints = (
            byte_values[:, 0].astype(np.int32)
            | (byte_values[:, 1].astype(np.int32) << 8)
            | (byte_values[:, 2].astype(np.int32) << 16)
        )
        ints = np.where(ints >= 1 << 23, ints - (1 << 24), ints)
        samples = ints.astype(np.float64) / float(1 << 23)
    elif sample_width == 4:
        samples = np.frombuffer(raw, dtype="<i4").astype(np.float64) / float(1 << 31)
    else:
        raise BusinessError(
            "GDA-E005", f"不支持的 PCM 位深 {sample_width * 8} bit: {path}"
        )

    return np.ascontiguousarray(samples, dtype=np.float64), sample_rate


def write_wav_mono_pcm16(path: Path, samples: np.ndarray, sample_rate: int) -> None:
    """Write deterministic 16-bit mono PCM audio."""

    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(np.asarray(samples, dtype=np.float64), -1.0, 1.0)
    quantized = np.round(clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(int(sample_rate))
        wav.writeframes(quantized.tobytes())


def write_wav_mono_pcm24(path: Path, samples: np.ndarray, sample_rate: int) -> None:
    """Write 24-bit mono PCM audio, useful for low-level analysis fixtures."""

    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(np.asarray(samples, dtype=np.float64), -1.0, 1.0)
    quantized = np.round(clipped * (2**23 - 1)).astype(np.int32)
    quantized = np.clip(quantized, -(2**23), 2**23 - 1)
    raw = bytearray()
    for value in quantized:
        raw.extend(struct.pack("<i", int(value))[:3])
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(3)
        wav.setframerate(int(sample_rate))
        wav.writeframes(bytes(raw))
