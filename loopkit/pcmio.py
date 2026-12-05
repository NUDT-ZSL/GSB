"""整数 PCM / 浮点原始数据 / WAV 的读写。

仓库样本为 44.1kHz、单声道、小端 16-bit 整数 PCM（``.pcm`` 裸流）。
处理内部统一使用 float64、幅度范围约 [-1, 1]。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy.io import wavfile

INT16_SCALE = 32768.0


def read_int16_pcm(path: str | Path) -> np.ndarray:
    """读取 int16 裸 PCM 为 float64（范围 [-1, 1]）。"""
    raw = np.fromfile(str(path), dtype="<i2")
    return raw.astype(np.float64) / INT16_SCALE


def write_int16_pcm(path: str | Path, x: np.ndarray) -> None:
    """把 float 数组量化为 int16 裸 PCM；写入前做限幅保证不越界。"""
    arr = np.asarray(x, dtype=np.float64)
    clipped = np.clip(arr, -1.0, 1.0)
    pcm = np.round(clipped * 32767.0).astype("<i2")
    pcm.tofile(str(path))


def write_f32_raw(path: str | Path, x: np.ndarray) -> None:
    """写入 float32 裸采样，用于逐采样对照（无损往返）。"""
    np.asarray(x, dtype="<f4").tofile(str(path))


def read_f32_raw(path: str | Path) -> np.ndarray:
    return np.fromfile(str(path), dtype="<f4").astype(np.float64)


def write_wav_int16(path: str | Path, x: np.ndarray, sample_rate: int) -> None:
    """写 16-bit PCM WAV（试听用）；先限幅。"""
    clipped = np.clip(np.asarray(x, dtype=np.float64), -1.0, 1.0)
    pcm = np.round(clipped * 32767.0).astype("<i2")
    wavfile.write(str(path), sample_rate, pcm)


def read_wav(path: str | Path) -> tuple[int, np.ndarray]:
    sample_rate, data = wavfile.read(str(path))
    if np.issubdtype(data.dtype, np.integer):
        x = data.astype(np.float64) / float(np.iinfo(data.dtype).max)
    else:
        x = data.astype(np.float64)
    return int(sample_rate), x


def file_sha256(path: str | Path, chunk: int = 1 << 20) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def bytes_sha256(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()
