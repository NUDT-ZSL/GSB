"""PCM conversion, WAV I/O, and deterministic quantization."""

from __future__ import annotations

import hashlib
import wave
from pathlib import Path

import numpy as np


FULL_SCALE = 32767.0


def float_to_int16(
    samples: np.ndarray,
    *,
    ceiling_linear: float | None = None,
) -> np.ndarray:
    """Quantize normalized floats to int16 with optional peak ceiling.

    The ceiling is applied to the quantized integer samples as well as the
    float values, so a peak-limited WAV cannot overshoot because of rounding.
    """

    values = np.asarray(samples, dtype=np.float64)
    if not np.all(np.isfinite(values)):
        raise ValueError("PCM samples contain NaN or infinity")
    rounded = np.rint(values * FULL_SCALE)
    limit = int(FULL_SCALE)
    if ceiling_linear is not None:
        if not 0.0 < ceiling_linear <= 1.0:
            raise ValueError("ceiling_linear must lie in (0, 1]")
        limit = min(limit, int(np.floor(ceiling_linear * FULL_SCALE + 1e-9)))
    rounded = np.clip(rounded, -limit, limit)
    return rounded.astype(np.int16)


def int16_to_float(samples: np.ndarray) -> np.ndarray:
    return np.asarray(samples, dtype=np.int16).astype(np.float64) / FULL_SCALE


def write_wav(path: str | Path, samples_int16: np.ndarray, sample_rate: int) -> None:
    """Write a mono 16-bit PCM WAV with a deterministic header."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    samples = np.ascontiguousarray(samples_int16, dtype=np.int16)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.setnframes(int(samples.shape[0]))
        handle.writeframes(samples.tobytes(order="C"))


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """Read a mono 16-bit PCM WAV."""

    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        frames = handle.getnframes()
        data = handle.readframes(frames)
    if channels != 1 or width != 2:
        raise ValueError("only mono 16-bit PCM WAV is supported")
    samples = np.frombuffer(data, dtype="<i2").copy()
    return samples.astype(np.int16), int(rate)


def save_npy(path: str | Path, array: np.ndarray) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, np.ascontiguousarray(array))


def load_npy(path: str | Path) -> np.ndarray:
    return np.load(Path(path), allow_pickle=False)


def sha256_array(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    return hashlib.sha256(contiguous.tobytes(order="C")).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
