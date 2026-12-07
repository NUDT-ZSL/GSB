"""单声道 WAV 波形读写（仅依赖 NumPy，支持 16-bit PCM 与 32-bit float）。"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """返回 (float64 单声道波形, 采样率)，波形幅度归一化到 [-1, 1]。"""
    with wave.open(str(path), "rb") as wav:
        channels = wav.getnchannels()
        sample_width = wav.getsampwidth()
        sample_rate = wav.getframerate()
        frames = wav.getnframes()
        raw = wav.readframes(frames)

    if sample_width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sample_width == 4:
        data = np.frombuffer(raw, dtype="<f4").astype(np.float64)
    else:
        raise ValueError(f"仅支持 16-bit PCM 或 32-bit float WAV，当前位宽 {sample_width}")

    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return data, sample_rate


def write_wav(path: str | Path, samples: np.ndarray, sample_rate: int) -> None:
    """把 [-1, 1] 浮点波形写成 16-bit PCM 单声道 WAV。"""
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = np.round(clipped * 32767.0).astype("<i2")
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.tobytes())

