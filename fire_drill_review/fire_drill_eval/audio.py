from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from .errors import InputError


def write_wav(path: str | Path, audio: np.ndarray, sample_rate: int) -> Path:
    """Write a deterministic 16-bit PCM WAV file with channels on axis 0."""
    array = np.asarray(audio, dtype=np.float64)
    if array.ndim == 1:
        array = array[None, :]
    if array.ndim != 2:
        raise InputError("audio must be 1-D or channel-first 2-D")
    if not np.all(np.isfinite(array)):
        raise InputError("audio contains NaN or infinite samples")

    pcm = np.clip(np.rint(array * 32767.0), -32768.0, 32767.0).astype("<i2")
    interleaved = np.ascontiguousarray(pcm.T).reshape(-1)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(target), "wb") as writer:
        writer.setnchannels(int(array.shape[0]))
        writer.setsampwidth(2)
        writer.setframerate(int(sample_rate))
        writer.writeframes(interleaved.tobytes())
    return target


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    target = Path(path)
    if not target.exists():
        raise InputError(f"录音文件不存在: {target}")
    try:
        with wave.open(str(target), "rb") as reader:
            channels = reader.getnchannels()
            sample_width = reader.getsampwidth()
            sample_rate = reader.getframerate()
            frame_count = reader.getnframes()
            raw = reader.readframes(frame_count)
    except wave.Error as exc:
        raise InputError(f"无法读取 WAV 文件 {target}: {exc}") from exc

    if sample_width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sample_width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise InputError(f"暂不支持 {sample_width * 8}-bit WAV: {target}")
    if channels > 1:
        data = data.reshape(-1, channels).T
    else:
        data = data[None, :]
    return np.ascontiguousarray(data), int(sample_rate)
