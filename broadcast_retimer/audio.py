from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from .errors import EXIT_INPUT, EXIT_SAMPLE_RATE, AppError


@dataclass
class AudioData:
    samples: np.ndarray
    sample_rate: int
    path: str
    duration_seconds: float
    subtype: str | None = None
    format: str | None = None


@dataclass
class Segment:
    index: int
    kind: str
    start_frame: int
    end_frame: int
    sample_start: int
    sample_end: int
    sample_rate: int

    @property
    def duration_samples(self) -> int:
        return self.sample_end - self.sample_start

    @property
    def duration_seconds(self) -> float:
        return self.duration_samples / self.sample_rate

    @property
    def duration_ms(self) -> float:
        return 1000.0 * self.duration_seconds

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "kind": self.kind,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "frame_count": self.end_frame - self.start_frame + 1,
            "sample_start": self.sample_start,
            "sample_end": self.sample_end,
            "sample_end_exclusive": self.sample_end,
            "duration_samples": self.duration_samples,
            "duration_ms": round(self.duration_ms, 6),
            "duration_seconds": round(self.duration_seconds, 9),
        }


@dataclass
class DetectionResult:
    sample_rate: int
    frame_length: int
    hop_length: int
    frame_ms: float
    hop_ms: float
    frame_starts: np.ndarray
    frame_ends: np.ndarray
    energy_db: np.ndarray
    flatness: np.ndarray
    raw_silence: np.ndarray
    silence: np.ndarray
    noise_floor_db: float
    energy_threshold_db: float
    flatness_threshold: float
    noise_quantile: float
    energy_margin_db: float
    min_silence_ms: float
    segments: list[Segment] = field(default_factory=list)
    merged_short_silence_runs: list[dict[str, Any]] = field(default_factory=list)

    @property
    def speech_segments(self) -> list[Segment]:
        return [segment for segment in self.segments if segment.kind == "speech"]

    @property
    def silence_segments(self) -> list[Segment]:
        return [segment for segment in self.segments if segment.kind == "silence"]

    @property
    def speech_samples(self) -> int:
        return sum(segment.duration_samples for segment in self.speech_segments)

    def segment_for_sample(self, sample: int) -> Segment:
        for segment in self.segments:
            if segment.sample_start <= sample < segment.sample_end:
                return segment
        return self.segments[-1]

    def as_dict(self, include_frames: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "params": {
                "frame_length_samples": self.frame_length,
                "hop_length_samples": self.hop_length,
                "frame_ms": self.frame_ms,
                "hop_ms": self.hop_ms,
                "noise_quantile": self.noise_quantile,
                "energy_margin_db": self.energy_margin_db,
                "flatness_threshold": self.flatness_threshold,
                "min_silence_ms": self.min_silence_ms,
            },
            "noise_floor_db": round(self.noise_floor_db, 9),
            "energy_threshold_db": round(self.energy_threshold_db, 9),
            "frame_count": int(len(self.energy_db)),
            "segment_count": len(self.segments),
            "speech_segment_count": len(self.speech_segments),
            "silence_segment_count": len(self.silence_segments),
            "speech_samples": self.speech_samples,
            "merged_short_silence_runs": self.merged_short_silence_runs,
            "segments": [segment.as_dict() for segment in self.segments],
            "speech_segments": [
                segment.as_dict() for segment in self.speech_segments
            ],
            "silence_segments": [
                segment.as_dict() for segment in self.silence_segments
            ],
        }
        if include_frames:
            payload["frames"] = [
                {
                    "index": index,
                    "sample_start": int(self.frame_starts[index]),
                    "sample_end": int(self.frame_ends[index]),
                    "energy_db": round(float(self.energy_db[index]), 9),
                    "spectral_flatness": round(float(self.flatness[index]), 9),
                    "raw_silence": bool(self.raw_silence[index]),
                    "silence": bool(self.silence[index]),
                }
                for index in range(len(self.energy_db))
            ]
        return payload


def read_audio(
    path: str | Path, expected_sample_rate: int | None = None
) -> AudioData:
    audio_path = Path(path)
    if not audio_path.exists():
        raise AppError(
            marker="unreadable_audio",
            message="录音文件不存在或无法读取",
            exit_code=EXIT_INPUT,
            details={"path": str(audio_path)},
        )
    try:
        info = sf.info(str(audio_path))
        data, sample_rate = sf.read(
            str(audio_path), dtype="float64", always_2d=True
        )
    except Exception as exc:
        raise AppError(
            marker="unreadable_audio",
            message="录音文件无法解析",
            exit_code=EXIT_INPUT,
            details={"path": str(audio_path), "reason": str(exc)},
        ) from exc
    if data.shape[0] == 0:
        raise AppError(
            marker="empty_audio",
            message="录音不包含音频样本",
            exit_code=EXIT_INPUT,
            details={"path": str(audio_path)},
        )
    if data.shape[1] != 1:
        raise AppError(
            marker="unsupported_channels",
            message="仅支持单声道录音",
            exit_code=EXIT_INPUT,
            details={"path": str(audio_path), "channels": int(data.shape[1])},
        )
    samples = np.asarray(data[:, 0], dtype=np.float64)
    if not np.all(np.isfinite(samples)):
        raise AppError(
            marker="invalid_audio_samples",
            message="录音包含 NaN 或无穷大样本",
            exit_code=EXIT_INPUT,
            details={"path": str(audio_path)},
        )
    if expected_sample_rate is not None and int(sample_rate) != int(
        expected_sample_rate
    ):
        raise AppError(
            marker="sample_rate_mismatch",
            message="录音采样率与配置不一致",
            exit_code=EXIT_SAMPLE_RATE,
            details={
                "path": str(audio_path),
                "actual_sample_rate": int(sample_rate),
                "expected_sample_rate": int(expected_sample_rate),
            },
        )
    return AudioData(
        samples=samples,
        sample_rate=int(sample_rate),
        path=str(audio_path),
        duration_seconds=len(samples) / float(sample_rate),
        subtype=getattr(info, "subtype", None),
        format=getattr(info, "format", None),
    )


def write_pcm_audio(path: str | Path, samples: np.ndarray, sample_rate: int) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(f".{target.name}.tmp")
    clipped = np.clip(np.asarray(samples, dtype=np.float64), -1.0, 1.0)
    try:
        sf.write(
            str(temp),
            clipped,
            int(sample_rate),
            subtype="PCM_16",
            format="WAV",
        )
        temp.replace(target)
    except Exception as exc:
        if temp.exists():
            temp.unlink(missing_ok=True)
        raise AppError(
            marker="audio_write_failed",
            message="重定时音频写入失败",
            exit_code=EXIT_INPUT,
            details={"path": str(target), "reason": str(exc)},
        ) from exc


def frame_count_for_length(
    sample_count: int, frame_length: int, hop_length: int
) -> int:
    if sample_count <= 0:
        return 0
    if sample_count <= frame_length:
        return 1
    return 1 + int(math.ceil((sample_count - frame_length) / hop_length))


def frame_layout(
    sample_count: int, frame_length: int, hop_length: int
) -> tuple[np.ndarray, np.ndarray]:
    count = frame_count_for_length(sample_count, frame_length, hop_length)
    starts = np.arange(count, dtype=np.int64) * hop_length
    ends = np.minimum(starts + frame_length, sample_count)
    return starts, ends


def energy_envelope(
    samples: np.ndarray,
    frame_length: int,
    hop_length: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    starts, ends = frame_layout(len(samples), frame_length, hop_length)
    energy_db = np.empty(len(starts), dtype=np.float64)
    for index, (start, end) in enumerate(zip(starts, ends)):
        frame = samples[start:end]
        if len(frame) < frame_length:
            frame = np.pad(frame, (0, frame_length - len(frame)))
        rms = float(np.sqrt(np.mean(np.square(frame))) + 1e-12)
        energy_db[index] = 20.0 * math.log10(rms)
    return energy_db, starts, ends


def detect_speech(
    samples: np.ndarray,
    sample_rate: int,
    frame_ms: float,
    hop_ms: float,
    noise_quantile: float,
    energy_margin_db: float,
    flatness_threshold: float,
    min_silence_ms: float,
) -> DetectionResult:
    frame_length = max(1, int(round(sample_rate * frame_ms / 1000.0)))
    hop_length = max(1, int(round(sample_rate * hop_ms / 1000.0)))
    starts, ends = frame_layout(len(samples), frame_length, hop_length)
    frame_count = len(starts)
    if frame_count == 0:
        raise AppError(
            marker="empty_audio",
            message="录音长度不足以分帧",
            exit_code=EXIT_INPUT,
        )

    energy_db = np.empty(frame_count, dtype=np.float64)
    flatness = np.empty(frame_count, dtype=np.float64)
    window = _analysis_window(frame_length)
    eps = 1e-20
    for index, (start, end) in enumerate(zip(starts, ends)):
        frame = np.asarray(samples[start:end], dtype=np.float64)
        if len(frame) < frame_length:
            frame = np.pad(frame, (0, frame_length - len(frame)))
        windowed = frame * window
        rms = float(np.sqrt(np.mean(np.square(frame))) + 1e-12)
        energy_db[index] = 20.0 * math.log10(rms)
        spectrum = np.abs(np.fft.rfft(windowed)) ** 2
        power = spectrum + eps
        mean_power = float(np.mean(power))
        if mean_power <= eps * 2.0:
            flatness[index] = 1.0
        else:
            value = math.exp(float(np.mean(np.log(power)))) / mean_power
            flatness[index] = min(1.0, max(0.0, value))

    noise_floor_db = float(np.quantile(energy_db, noise_quantile))
    energy_threshold_db = noise_floor_db + energy_margin_db
    low_energy = energy_db <= energy_threshold_db
    high_flatness = flatness >= flatness_threshold
    raw_silence = low_energy & high_flatness
    silence = raw_silence.copy()
    merged = _merge_short_silence_runs(
        silence,
        sample_rate=sample_rate,
        hop_length=hop_length,
        sample_count=len(samples),
        min_silence_ms=min_silence_ms,
    )
    segments = _segments_from_labels(
        silence,
        sample_count=len(samples),
        sample_rate=sample_rate,
        hop_length=hop_length,
    )
    return DetectionResult(
        sample_rate=sample_rate,
        frame_length=frame_length,
        hop_length=hop_length,
        frame_ms=frame_ms,
        hop_ms=hop_ms,
        frame_starts=starts,
        frame_ends=ends,
        energy_db=energy_db,
        flatness=flatness,
        raw_silence=raw_silence,
        silence=silence,
        noise_floor_db=noise_floor_db,
        energy_threshold_db=energy_threshold_db,
        flatness_threshold=flatness_threshold,
        noise_quantile=noise_quantile,
        energy_margin_db=energy_margin_db,
        min_silence_ms=min_silence_ms,
        segments=segments,
        merged_short_silence_runs=merged,
    )


def _analysis_window(frame_length: int) -> np.ndarray:
    if frame_length <= 1:
        return np.ones(frame_length, dtype=np.float64)
    return np.hanning(frame_length).astype(np.float64)


def _merge_short_silence_runs(
    silence: np.ndarray,
    sample_rate: int,
    hop_length: int,
    sample_count: int,
    min_silence_ms: float,
) -> list[dict[str, Any]]:
    runs: list[tuple[int, int]] = []
    index = 0
    while index < len(silence):
        if not silence[index]:
            index += 1
            continue
        start = index
        while index + 1 < len(silence) and silence[index + 1]:
            index += 1
        runs.append((start, index))
        index += 1
    merged: list[dict[str, Any]] = []
    for start, end in runs:
        has_voice_left = start > 0 and not silence[start - 1]
        has_voice_right = end + 1 < len(silence) and not silence[end + 1]
        sample_end = min(sample_count, (end + 1) * hop_length)
        duration_ms = (sample_end - start * hop_length) * 1000.0 / sample_rate
        if duration_ms < min_silence_ms and has_voice_left and has_voice_right:
            silence[start : end + 1] = False
            merged.append(
                {
                    "start_frame": start,
                    "end_frame": end,
                    "sample_start": start * hop_length,
                    "sample_end": sample_end,
                    "duration_ms": round(duration_ms, 6),
                    "action": "merged_into_adjacent_speech",
                }
            )
    return merged


def _segments_from_labels(
    silence: np.ndarray,
    sample_count: int,
    sample_rate: int,
    hop_length: int,
) -> list[Segment]:
    segments: list[Segment] = []
    index = 0
    while index < len(silence):
        kind = "silence" if silence[index] else "speech"
        start = index
        while index + 1 < len(silence) and silence[index + 1] == silence[start]:
            index += 1
        end = index
        sample_start = 0 if start == 0 else start * hop_length
        sample_end = sample_count if end + 1 >= len(silence) else (end + 1) * hop_length
        if sample_end <= sample_start:
            sample_end = min(sample_count, sample_start + hop_length)
        segments.append(
            Segment(
                index=len(segments),
                kind=kind,
                start_frame=start,
                end_frame=end,
                sample_start=int(sample_start),
                sample_end=int(sample_end),
                sample_rate=sample_rate,
            )
        )
        index += 1
    return segments


def segment_summary(detection: DetectionResult) -> dict[str, Any]:
    return {
        "speech_segments": [asdict(segment) for segment in detection.speech_segments],
        "silence_segments": [asdict(segment) for segment in detection.silence_segments],
    }
