from __future__ import annotations

import hashlib
import math
import wave
from pathlib import Path
from typing import Any

import numpy as np


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wav:
        if wav.getnchannels() != 1:
            raise ValueError("only mono PCM WAV is supported")
        if wav.getsampwidth() != 2:
            raise ValueError("only 16-bit PCM WAV is supported")
        sample_rate = wav.getframerate()
        data = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    return data.astype(np.float64) / 32768.0, sample_rate


def float_to_pcm16(signal: np.ndarray) -> np.ndarray:
    values = np.asarray(signal, dtype=np.float64)
    values = np.nan_to_num(values, nan=0.0, posinf=0.0, neginf=0.0)
    return np.clip(np.rint(values * 32767.0), -32768, 32767).astype("<i2")


def pcm16_to_float(signal: np.ndarray) -> np.ndarray:
    return np.asarray(signal, dtype=np.float64) / 32767.0


def write_wav(path: str | Path, signal: np.ndarray, sample_rate: int) -> None:
    """Write a deterministic 16-bit mono PCM WAV."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = signal if signal.dtype == np.int16 else float_to_pcm16(signal)
    pcm = np.asarray(pcm, dtype="<i2").reshape(-1)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(int(sample_rate))
        wav.writeframes(pcm.tobytes())


def sha256_bytes(data: bytes | bytearray | memoryview) -> str:
    return hashlib.sha256(bytes(data)).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def framed_signal(
    signal: np.ndarray, frame_size: int, hop_size: int
) -> tuple[np.ndarray, np.ndarray]:
    values = np.asarray(signal, dtype=np.float64)
    if values.size < frame_size:
        values = np.pad(values, (0, frame_size - values.size))
    count = 1 + max(0, (values.size - frame_size) // hop_size)
    starts = np.arange(count, dtype=np.int64) * hop_size
    index = starts[:, None] + np.arange(frame_size, dtype=np.int64)[None, :]
    return values[index], starts


def frame_energy_db(frames: np.ndarray) -> np.ndarray:
    power = np.mean(np.square(frames), axis=1)
    return 10.0 * np.log10(np.maximum(power, 1e-12))


def rms(signal: np.ndarray) -> float:
    values = np.asarray(signal, dtype=np.float64)
    if values.size == 0:
        return 0.0
    return float(math.sqrt(float(np.mean(np.square(values)))))


def db_ratio(output: np.ndarray, reference: np.ndarray) -> float:
    out_rms = rms(output)
    ref_rms = rms(reference)
    if out_rms <= 1e-12 or ref_rms <= 1e-12:
        return 0.0
    return float(20.0 * math.log10(out_rms / ref_rms))


def finite_or_none(value: Any) -> Any:
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, dict):
        return {str(k): finite_or_none(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite_or_none(v) for v in value]
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.ndarray):
        return finite_or_none(value.tolist())
    return value
