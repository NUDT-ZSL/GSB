"""整型 PCM WAV 的确定性读写。

仅使用标准库 ``wave`` + NumPy，支持 8/16/24/32 位整型 PCM。
写入时使用固定的 ``rint + clip`` 量化路径，保证同一浮点输入在同一
环境下产出逐字节一致的 WAV 数据块。
"""

from __future__ import annotations

import hashlib
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .errors import ErrorCode, fail

SUPPORTED_BITS = (8, 16, 24, 32)


@dataclass(frozen=True)
class WavHeader:
    sample_rate: int
    sample_width_bits: int
    channels: int
    frame_count: int


def read_wav_header(path: str | Path) -> WavHeader:
    path = Path(path)
    if not path.exists():
        fail(ErrorCode.AUDIO_NOT_FOUND, f"音频文件不存在: {path}", location=str(path))
    try:
        with wave.open(str(path), "rb") as wf:
            width_bytes = wf.getsampwidth()
            return WavHeader(
                sample_rate=int(wf.getframerate()),
                sample_width_bits=int(width_bytes) * 8,
                channels=int(wf.getnchannels()),
                frame_count=int(wf.getnframes()),
            )
    except wave.Error as exc:
        fail(
            ErrorCode.PCM_NOT_INTEGER,
            f"无法按整型 PCM WAV 解析 {path}: {exc}",
            location=str(path),
        )


def _decode_pcm(data: bytes, bits: int, channels: int) -> np.ndarray:
    if bits == 8:
        raw = np.frombuffer(data, dtype=np.uint8).astype(np.float64)
        samples = (raw - 128.0) / 128.0
    elif bits == 16:
        raw = np.frombuffer(data, dtype="<i2").astype(np.float64)
        samples = raw / 32768.0
    elif bits == 24:
        b = np.frombuffer(data, dtype=np.uint8).reshape(-1, 3)
        signed = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        signed = np.where(signed & 0x800000, signed - (1 << 24), signed)
        samples = signed.astype(np.float64) / 8388608.0
    elif bits == 32:
        raw = np.frombuffer(data, dtype="<i4").astype(np.float64)
        samples = raw / 2147483648.0
    else:  # pragma: no cover - 由调用方校验
        fail(
            ErrorCode.PCM_WIDTH_UNSUPPORTED,
            f"不支持的整型 PCM 位宽 {bits} bit",
            location="wav.sample_width",
            expected=list(SUPPORTED_BITS),
            actual=bits,
        )
    if channels > 1:
        samples = samples.reshape(-1, channels)
    return samples


def read_pcm_wav(path: str | Path) -> tuple[np.ndarray, WavHeader]:
    """读取 WAV，返回 ``(float64 样本, 头信息)``；单声道为一维数组。"""
    header = read_wav_header(path)
    if header.sample_width_bits not in SUPPORTED_BITS:
        fail(
            ErrorCode.PCM_WIDTH_UNSUPPORTED,
            f"不支持的 PCM 位宽 {header.sample_width_bits} bit",
            location=str(path),
            expected=list(SUPPORTED_BITS),
            actual=header.sample_width_bits,
        )
    with wave.open(str(path), "rb") as wf:
        data = wf.readframes(wf.getnframes())
    samples = _decode_pcm(data, header.sample_width_bits, header.channels)
    return samples, header


def _quantize(samples: np.ndarray, bits: int) -> bytes:
    x = np.asarray(samples, dtype=np.float64)
    if bits == 8:
        q = np.rint(np.clip(x * 127.0 + 128.0, 0.0, 255.0)).astype(np.uint8)
        return q.tobytes()
    if bits == 16:
        q = np.rint(np.clip(x * 32767.0, -32768.0, 32767.0)).astype("<i2")
        return q.tobytes()
    if bits == 24:
        q = np.rint(np.clip(x * 8388607.0, -8388608.0, 8388607.0)).astype(np.int64)
        out = np.empty((q.size, 3), dtype=np.uint8)
        out[:, 0] = q & 0xFF
        out[:, 1] = (q >> 8) & 0xFF
        out[:, 2] = (q >> 16) & 0xFF
        return out.tobytes()
    if bits == 32:
        q = np.rint(np.clip(x * 2147483647.0, -2147483648.0, 2147483647.0)).astype("<i4")
        return q.tobytes()
    fail(
        ErrorCode.PCM_WIDTH_UNSUPPORTED,
        f"不支持写出的 PCM 位宽 {bits} bit",
        location="write_pcm_wav(bits)",
        expected=list(SUPPORTED_BITS),
        actual=bits,
    )


def write_pcm_wav(
    path: str | Path,
    samples: np.ndarray,
    sample_rate: int,
    bits: int = 16,
    channels: int = 1,
) -> Path:
    """把 float 样本写成确定性整型 PCM WAV（不写任何时间戳元数据）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _quantize(np.asarray(samples, dtype=np.float64).reshape(-1), bits)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(bits // 8)
        wf.setframerate(int(sample_rate))
        wf.writeframes(data)
    return path


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
