from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import io
from pathlib import Path
import wave

import numpy as np

from .errors import AppError


@dataclass
class LoadedAudio:
    samples: np.ndarray
    sample_rate: int
    channels: int
    source_sample_rate: int
    duration_seconds: float
    fingerprint: str


def load_segment_audio(
    *,
    samples: object | None = None,
    wav_path: str | None = None,
    wav_base64: str | None = None,
    sample_rate: int,
    channels: int,
    start_time: float = 0.0,
    end_time: float | None = None,
    target_sample_rate: int = 8000,
) -> LoadedAudio | None:
    if sample_rate <= 0:
        raise AppError("MISSING_CHANNEL_METADATA", "采样率必须为正整数")
    if channels <= 0:
        raise AppError("MISSING_CHANNEL_METADATA", "声道数必须为正整数")

    source = None
    source_rate = sample_rate
    source_channels = channels

    if samples is not None:
        try:
            array = np.asarray(samples, dtype=np.float64)
        except (TypeError, ValueError) as exc:
            raise AppError("INVALID_AUDIO", "samples 必须是数值数组") from exc
        if array.ndim == 0:
            raise AppError("INVALID_AUDIO", "samples 不能是标量")
        if array.ndim > 2:
            raise AppError("INVALID_AUDIO", "samples 最多支持二维数组")
        source = array
    elif wav_path:
        source, source_rate, source_channels = _read_wav_path(wav_path)
    elif wav_base64:
        source, source_rate, source_channels = _read_wav_base64(wav_base64)
    else:
        return None

    if source_rate != sample_rate:
        raise AppError(
            "INVALID_AUDIO",
            f"采样率元数据 {sample_rate} Hz 与音频实际采样率 {source_rate} Hz 不一致",
        )
    if source_channels != channels:
        raise AppError(
            "INVALID_AUDIO",
            f"声道元数据 {channels} 与音频实际声道数 {source_channels} 不一致",
        )

    mono = _downmix(source, channels)
    if mono.size == 0:
        raise AppError("INVALID_AUDIO", "音频为空")
    if not np.all(np.isfinite(mono)):
        raise AppError("INVALID_AUDIO", "音频包含 NaN 或无穷值")

    actual_duration = mono.size / float(sample_rate)
    start = float(start_time or 0.0)
    end = actual_duration if end_time is None else float(end_time)
    if start < 0 or end <= start:
        raise AppError("INVALID_AUDIO", "起止时间无效")
    if start >= actual_duration:
        raise AppError(
            "INVALID_AUDIO",
            f"起始时间 {start:.3f}s 超出音频长度 {actual_duration:.3f}s",
        )
    if end > actual_duration + 0.05:
        raise AppError(
            "INVALID_AUDIO",
            f"结束时间 {end:.3f}s 超出音频长度 {actual_duration:.3f}s",
        )
    first = min(mono.size, int(round(start * sample_rate)))
    last = min(mono.size, int(round(end * sample_rate)))
    mono = mono[first:last]
    if mono.size == 0:
        raise AppError("INVALID_AUDIO", "裁剪后的音频为空")

    peak = float(np.max(np.abs(mono)))
    if peak > 0:
        mono = np.clip(mono / peak, -1.0, 1.0)

    if sample_rate != target_sample_rate and mono.size:
        mono = _resample_linear(mono, sample_rate, target_sample_rate)
        working_rate = target_sample_rate
    else:
        working_rate = sample_rate

    payload = np.ascontiguousarray(mono.astype("<f4", copy=False)).tobytes()
    digest = hashlib.sha256(
        payload
        + f"|sr={working_rate}|src={sample_rate}|ch={channels}".encode("ascii")
    ).hexdigest()
    return LoadedAudio(
        samples=mono.astype(np.float64, copy=False),
        sample_rate=working_rate,
        channels=channels,
        source_sample_rate=sample_rate,
        duration_seconds=mono.size / float(working_rate),
        fingerprint=digest,
    )


def _downmix(array: np.ndarray, channels: int) -> np.ndarray:
    if array.ndim == 1:
        if channels != 1:
            raise AppError("INVALID_AUDIO", "一维 samples 只能对应单声道")
        return array
    if array.ndim == 2:
        if array.shape[1] == channels:
            return np.mean(array, axis=1)
        if array.shape[0] == channels:
            return np.mean(array, axis=0)
    raise AppError(
        "INVALID_AUDIO",
        f"二维 samples 形状 {array.shape} 与声道数 {channels} 不匹配",
    )


def _resample_linear(samples: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    target_length = max(1, int(round(samples.size * target_rate / source_rate)))
    source_positions = np.arange(samples.size, dtype=np.float64)
    target_positions = np.arange(target_length, dtype=np.float64) * (
        source_rate / target_rate
    )
    target_positions = np.minimum(target_positions, samples.size - 1)
    return np.interp(target_positions, source_positions, samples)


def _read_wav_path(path: str) -> tuple[np.ndarray, int, int]:
    candidate = Path(path)
    if not candidate.exists() or not candidate.is_file():
        raise AppError("INVALID_AUDIO", f"WAV 文件不存在: {path}")
    try:
        with wave.open(str(candidate), "rb") as wav:
            return _read_wav_stream(wav)
    except (wave.Error, EOFError, OSError, ValueError) as exc:
        raise AppError("INVALID_AUDIO", f"无法读取 WAV 文件: {path}") from exc


def _read_wav_base64(value: str) -> tuple[np.ndarray, int, int]:
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, TypeError) as exc:
        raise AppError("INVALID_AUDIO", "wav_base64 不是合法 Base64") from exc
    try:
        with wave.open(io.BytesIO(raw), "rb") as wav:
            return _read_wav_stream(wav)
    except (wave.Error, EOFError, OSError, ValueError) as exc:
        raise AppError("INVALID_AUDIO", "wav_base64 不是合法 PCM WAV") from exc


def _read_wav_stream(wav: wave.Wave_read) -> tuple[np.ndarray, int, int]:
    channels = wav.getnchannels()
    sample_rate = wav.getframerate()
    sample_width = wav.getsampwidth()
    frame_count = wav.getnframes()
    raw = wav.readframes(frame_count)
    if sample_width == 1:
        data = np.frombuffer(raw, dtype=np.uint8).astype(np.float64)
        data = (data - 128.0) / 128.0
    elif sample_width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sample_width == 3:
        bytes_data = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        values = (
            bytes_data[:, 0].astype(np.int32)
            | (bytes_data[:, 1].astype(np.int32) << 8)
            | (bytes_data[:, 2].astype(np.int32) << 16)
        )
        values = np.where(values >= 1 << 23, values - (1 << 24), values)
        data = values.astype(np.float64) / float(1 << 23)
    elif sample_width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise AppError("INVALID_AUDIO", f"不支持的 WAV 采样位宽: {sample_width * 8} bit")
    if data.size % channels != 0:
        raise AppError("INVALID_AUDIO", "WAV 样本数不能被声道数整除")
    return data.reshape(-1, channels), sample_rate, channels
