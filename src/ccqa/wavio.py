"""单声道 16bit PCM WAV 的读写与流式分块读取，仅依赖标准库与 NumPy。"""

from __future__ import annotations

import wave

import numpy as np

from .config import SAMPLE_RATE


def read_wav(path: str) -> tuple[np.ndarray, int]:
    """读取整段 WAV，返回 float32 单声道波形与采样率。"""
    with wave.open(path, "rb") as wav_file:
        channels = wav_file.getnchannels()
        sample_width = wav_file.getsampwidth()
        sample_rate = wav_file.getframerate()
        frame_count = wav_file.getnframes()
        raw = wav_file.readframes(frame_count)

    if sample_width != 2:
        raise ValueError(f"仅支持 16bit PCM WAV，当前位宽: {sample_width * 8}")

    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, sample_rate


def write_wav(path: str, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767).astype("<i2")
    with wave.open(path, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm.tobytes())


class StreamingWavReader:
    """按固定秒数分块读取 WAV，避免长通话全量载入内存。

    每次返回的块之间保留一个重叠窗口（一个分析帧长度），
    供 VAD 状态机在块边界延续语音/静音判定。
    """

    def __init__(self, path: str, chunk_seconds: float, overlap_samples: int):
        self._wav = wave.open(path, "rb")
        if self._wav.getsampwidth() != 2 or self._wav.getnchannels() != 1:
            self._wav.close()
            raise ValueError("流式读取仅支持单声道 16bit PCM WAV")
        self.sample_rate = self._wav.getframerate()
        self.total_frames = self._wav.getnframes()
        self.chunk_frames = int(chunk_seconds * self.sample_rate)
        self.overlap_samples = overlap_samples
        self._cursor = 0
        self._tail = np.zeros(0, dtype=np.float32)

    @property
    def duration(self) -> float:
        return self.total_frames / self.sample_rate

    def __iter__(self) -> "StreamingWavReader":
        return self

    def __next__(self) -> tuple[np.ndarray, int]:
        if self._cursor >= self.total_frames:
            self._wav.close()
            raise StopIteration
        start = self._cursor
        count = min(self.chunk_frames, self.total_frames - start)
        raw = self._wav.readframes(count)
        block = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        self._cursor += count
        # 上一块结尾拼到本块开头，保证跨块帧不丢失
        block = np.concatenate([self._tail, block]) if self._tail.size else block
        block_start = start - self._tail.size
        self._tail = block[-self.overlap_samples:].copy() if self.overlap_samples else np.zeros(0, np.float32)
        return block, max(block_start, 0)

    def close(self) -> None:
        try:
            self._wav.close()
        except Exception:
            pass
