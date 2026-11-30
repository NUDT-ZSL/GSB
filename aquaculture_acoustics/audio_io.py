from __future__ import annotations

import json
import math
import wave
from pathlib import Path
from typing import Any

import numpy as np


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """Read PCM WAV as float samples with shape (samples, channels)."""
    wav_path = Path(path).expanduser().resolve()
    with wave.open(str(wav_path), "rb") as handle:
        channels = handle.getnchannels()
        sample_width = handle.getsampwidth()
        sample_rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())

    if sample_width == 1:
        values = np.frombuffer(raw, dtype=np.uint8).astype(np.float64)
        values = (values - 128.0) / 128.0
    elif sample_width == 2:
        values = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sample_width == 3:
        bytes_ = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        integers = (
            bytes_[:, 0].astype(np.int32)
            | (bytes_[:, 1].astype(np.int32) << 8)
            | (bytes_[:, 2].astype(np.int32) << 16)
        )
        integers = np.where(integers & 0x800000, integers - 0x1000000, integers)
        values = integers.astype(np.float64) / 8388608.0
    elif sample_width == 4:
        values = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"不支持的 WAV 采样位宽: {sample_width * 8} bit")

    if channels <= 0:
        raise ValueError("WAV 通道数非法")
    if values.size % channels != 0:
        raise ValueError("WAV 采样点数量不能按通道数整除")
    audio = values.reshape(-1, channels)
    return audio, int(sample_rate)


def write_wav(path: str | Path, audio: np.ndarray, sample_rate: int) -> None:
    """Write a deterministic 16-bit PCM WAV."""
    wav_path = Path(path).expanduser().resolve()
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    array = np.asarray(audio, dtype=np.float64)
    if array.ndim == 1:
        array = array[:, None]
    if array.ndim != 2:
        raise ValueError("音频数组应为 (samples,) 或 (samples, channels)")
    pcm = np.clip(np.rint(array * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(str(wav_path), "wb") as handle:
        handle.setnchannels(array.shape[1])
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.writeframes(pcm.tobytes())


def resample_audio(audio: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    array = np.asarray(audio, dtype=np.float64)
    if array.ndim == 1:
        array = array[:, None]
    if source_rate == target_rate or array.shape[0] == 0:
        return array
    duration = array.shape[0] / float(source_rate)
    target_count = max(1, int(round(duration * target_rate)))
    source_positions = np.arange(array.shape[0], dtype=np.float64) / source_rate
    target_positions = np.arange(target_count, dtype=np.float64) / target_rate
    result = np.empty((target_count, array.shape[1]), dtype=np.float64)
    for channel in range(array.shape[1]):
        result[:, channel] = np.interp(
            target_positions, source_positions, array[:, channel]
        )
    return result


def rms(audio: np.ndarray) -> float:
    values = np.asarray(audio, dtype=np.float64)
    return float(math.sqrt(float(np.mean(values * values)) + 1e-30))


class ManifestError(ValueError):
    pass


def load_manifest(path: str | Path) -> tuple[dict[str, Any], Path]:
    manifest_path = Path(path).expanduser().resolve()
    with manifest_path.open("r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    if not isinstance(manifest, dict):
        raise ManifestError("manifest 顶层必须是 JSON 对象")
    return manifest, manifest_path.parent


def resolve_local_path(base: Path, value: str | Path) -> Path:
    text = str(value)
    if "://" in text:
        raise ManifestError(f"只允许本地文件路径，拒绝外部资源: {text}")
    path = Path(text)
    if not path.is_absolute():
        path = base / path
    return path.expanduser().resolve()
