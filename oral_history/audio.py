"""16-bit PCM WAV I/O without third-party dependencies."""

from __future__ import annotations

import array
import math
import sys
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .errors import unsupported_audio_format, wav_error


INT16_MIN = -32768
INT16_MAX = 32767


@dataclass
class Recording:
    sample_rate: int
    channels: list[list[int]]

    @property
    def channel_count(self) -> int:
        return len(self.channels)

    @property
    def frame_count(self) -> int:
        return len(self.channels[0]) if self.channels else 0

    def mono(self) -> list[int]:
        if self.channel_count == 1:
            return list(self.channels[0])
        count = self.channel_count
        return [
            int(round(sum(channel[index] for channel in self.channels) / count))
            for index in range(self.frame_count)
        ]

    def copy(self) -> "Recording":
        return Recording(self.sample_rate, [list(channel) for channel in self.channels])


def _decode_pcm_frames(raw: bytes, channels: int) -> list[list[int]]:
    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if len(samples) % channels:
        raise wav_error("PCM 帧字节数不能整除声道数", sample_values=len(samples), channels=channels)
    return [list(samples[channel::channels]) for channel in range(channels)]


def _encode_pcm_frames(channels: list[list[int]]) -> bytes:
    if not channels:
        return b""
    frames = len(channels[0])
    if any(len(channel) != frames for channel in channels):
        raise wav_error("各声道样本数不一致")
    interleaved = array.array("h")
    count = len(channels)
    for index in range(frames):
        for channel in channels:
            value = channel[index]
            interleaved.append(max(INT16_MIN, min(INT16_MAX, int(round(value)))))
    if sys.byteorder != "little":
        interleaved.byteswap()
    return interleaved.tobytes()


def read_wav(path: str | Path) -> Recording:
    path = Path(path)
    try:
        with wave.open(str(path), "rb") as wav:
            if wav.getsampwidth() != 2 or wav.getcomptype() != "NONE":
                raise unsupported_audio_format(
                    "仅支持 16-bit 未压缩 PCM WAV",
                    path=str(path),
                    sample_width=wav.getsampwidth() * 8,
                    compression=wav.getcomptype(),
                )
            channels = wav.getnchannels()
            rate = wav.getframerate()
            raw = wav.readframes(wav.getnframes())
    except (wave.Error, EOFError, OSError) as exc:
        raise wav_error(f"无法读取 WAV: {exc}", path=str(path)) from exc
    decoded = _decode_pcm_frames(raw, channels)
    if not decoded or not decoded[0]:
        raise wav_error("WAV 不包含音频样本", path=str(path))
    return Recording(rate, decoded)


def validate_audio_format(recording: Recording, config: dict, path: str | Path) -> None:
    allowed_rates = config["audio"]["allowed_sample_rates"]
    allowed_channels = config["audio"]["allowed_channels"]
    if recording.sample_rate not in allowed_rates:
        raise unsupported_audio_format(
            f"采样率 {recording.sample_rate} Hz 超出预设范围 {allowed_rates}",
            path=str(path),
            sample_rate=recording.sample_rate,
            allowed_sample_rates=allowed_rates,
        )
    if recording.channel_count not in allowed_channels:
        raise unsupported_audio_format(
            f"声道数 {recording.channel_count} 超出预设范围 {allowed_channels}",
            path=str(path),
            channels=recording.channel_count,
            allowed_channels=allowed_channels,
        )


def write_wav(path: str | Path, recording: Recording) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(recording.channel_count)
            wav.setsampwidth(2)
            wav.setframerate(recording.sample_rate)
            wav.writeframes(_encode_pcm_frames(recording.channels))
    except (wave.Error, OSError) as exc:
        raise wav_error(f"无法写入 WAV: {exc}", path=str(path)) from exc


def slice_mono(samples: list[int], start: int, end: int) -> list[int]:
    return samples[max(0, start): max(0, end)]


def rms(samples: Iterable[int]) -> float:
    values = list(samples)
    if not values:
        return 0.0
    return math.sqrt(sum(float(value) * value for value in values) / len(values))


def power(samples: Iterable[int]) -> float:
    values = list(samples)
    if not values:
        return 0.0
    return sum(float(value) * value for value in values)


def db_ratio(numerator: float, denominator: float) -> float | None:
    if denominator <= 0:
        return None
    if numerator <= 0:
        return float("-inf")
    return 10.0 * math.log10(numerator / denominator)


def set_channel_slice(channel: list[int], start: int, values: list[float]) -> None:
    for offset, value in enumerate(values):
        channel[start + offset] = max(INT16_MIN, min(INT16_MAX, int(round(value))))
