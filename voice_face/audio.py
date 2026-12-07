"""Audio decoding and frame-level acoustic feature extraction."""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import GenerationConfig
from .errors import BusinessError, E_AUDIO, E_INPUT


@dataclass(frozen=True)
class AudioFeatures:
    samples: np.ndarray
    sample_rate: int
    frame_size: int
    hop_samples: int
    starts: np.ndarray
    rms: np.ndarray
    energy: np.ndarray
    peak: np.ndarray
    f0_hz: np.ndarray
    voiced: np.ndarray
    silent: np.ndarray
    high_energy: np.ndarray
    octave_corrections: int
    duration_sec: float

    @property
    def frame_count(self) -> int:
        return int(self.rms.size)

    @property
    def frames_per_second(self) -> float:
        return self.sample_rate / self.hop_samples


def _decode_pcm(raw: bytes, sample_width: int, channels: int) -> np.ndarray:
    if channels <= 0:
        raise BusinessError(E_AUDIO, "WAV 声道数无效")
    if sample_width == 1:
        data = np.frombuffer(raw, dtype=np.uint8).astype(np.float64)
        data = (data - 128.0) / 128.0
    elif sample_width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sample_width == 3:
        bytes_array = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        values = (
            bytes_array[:, 0].astype(np.int32)
            | (bytes_array[:, 1].astype(np.int32) << 8)
            | (bytes_array[:, 2].astype(np.int32) << 16)
        )
        values = np.where(values >= 0x800000, values - 0x1000000, values)
        data = values.astype(np.float64) / 8388608.0
    elif sample_width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise BusinessError(E_AUDIO, f"不支持的 WAV 采样位宽: {sample_width}")
    if data.size % channels != 0:
        raise BusinessError(E_AUDIO, "WAV 采样数据与声道数不匹配")
    return data.reshape(-1, channels).mean(axis=1)


def read_audio(path: str | Path) -> tuple[np.ndarray, int]:
    """Read mono mono float samples in roughly [-1, 1]."""

    source = Path(path)
    if not source.is_file():
        raise BusinessError(E_INPUT, f"语音片段不存在: {source}")
    suffix = source.suffix.lower()
    if suffix == ".npy":
        try:
            value = np.load(source, allow_pickle=False)
        except (OSError, ValueError) as exc:
            raise BusinessError(E_AUDIO, f"NPY 语音读取失败: {exc}") from None
        if value.ndim == 2:
            value = value.mean(axis=1)
        if value.ndim != 1:
            raise BusinessError(E_AUDIO, "NPY 语音必须为一维或二维数组")
        samples = np.asarray(value, dtype=np.float64)
        # NPY input is interpreted as already normalized, unless it is plainly
        # integer-scaled data.
        if not np.all(np.isfinite(samples)):
            raise BusinessError(E_AUDIO, "NPY 语音包含非有限数值")
        if samples.size and float(np.max(np.abs(samples))) > 1.5:
            samples = samples / 32768.0
        return samples, 16000
    if suffix != ".wav":
        raise BusinessError(E_AUDIO, f"不支持的语音格式: {source.suffix}")
    try:
        with wave.open(str(source), "rb") as handle:
            channels = handle.getnchannels()
            sample_width = handle.getsampwidth()
            sample_rate = handle.getframerate()
            frame_count = handle.getnframes()
            raw = handle.readframes(frame_count)
    except (wave.Error, OSError) as exc:
        raise BusinessError(E_AUDIO, f"WAV 语音读取失败: {exc}") from None
    if sample_rate <= 0:
        raise BusinessError(E_AUDIO, "WAV 采样率无效")
    samples = _decode_pcm(raw, sample_width, channels)
    if samples.size == 0:
        raise BusinessError(E_AUDIO, "WAV 语音为空")
    if not np.all(np.isfinite(samples)):
        raise BusinessError(E_AUDIO, "WAV 语音包含非有限数值")
    return np.ascontiguousarray(samples), int(sample_rate)


def correct_octave_jumps(
    f0_hz: np.ndarray,
    voiced: np.ndarray,
    f0_min: float,
    f0_max: float,
) -> tuple[np.ndarray, int]:
    """Suppress common one-octave autocorrelation errors.

    A candidate is halved or doubled only when it is an isolated outlier
    relative to the local voiced median and lands close to that median. This
    preserves real, sustained pitch changes at phoneme boundaries.
    """

    corrected = np.asarray(f0_hz, dtype=np.float64).copy()
    mask = np.asarray(voiced, dtype=bool) & (corrected > 0)
    count = 0
    for index in range(corrected.size):
        if not mask[index]:
            continue
        current = float(corrected[index])
        neighbor_indices = [
            candidate_index
            for candidate_index in range(
                max(0, index - 3), min(corrected.size, index + 4)
            )
            if candidate_index != index and mask[candidate_index]
        ]
        if neighbor_indices:
            reference = float(
                np.median(corrected[np.asarray(neighbor_indices, dtype=np.int64)])
            )
            candidate: float | None = None
            if current / reference >= 1.70:
                candidate = current / 2.0
            elif reference / current >= 1.70:
                candidate = current * 2.0
            if (
                candidate is not None
                and f0_min <= candidate <= f0_max
                and abs(candidate - reference) / reference <= 0.35
            ):
                current = candidate
                corrected[index] = candidate
                count += 1
    return corrected, count


def _frame_pitch(
    frame: np.ndarray,
    sample_rate: int,
    f0_min: float,
    f0_max: float,
    voiced_threshold: float,
) -> tuple[float, bool]:
    if frame.size < 8:
        return 0.0, False
    centered = frame - float(np.mean(frame))
    windowed = centered * np.hanning(frame.size)
    if not np.any(windowed):
        return 0.0, False
    nfft = 1 << (2 * frame.size - 1).bit_length()
    spectrum = np.fft.rfft(windowed, nfft)
    autocorrelation = np.fft.irfft(spectrum * np.conj(spectrum), nfft)[: frame.size]
    if autocorrelation[0] <= 0:
        return 0.0, False
    autocorrelation = autocorrelation / autocorrelation[0]
    min_lag = max(2, int(np.floor(sample_rate / f0_max)))
    max_lag = min(frame.size - 2, int(np.ceil(sample_rate / f0_min)))
    if min_lag >= max_lag:
        return 0.0, False
    search = autocorrelation[min_lag : max_lag + 1]
    relative_index = int(np.argmax(search))
    confidence = float(search[relative_index])
    if confidence < voiced_threshold:
        return 0.0, False
    # A harmonic-rich voiced frame often has a near-equal autocorrelation peak
    # at twice the true period. Prefer the smallest local peak that is close to
    # the global maximum; this suppresses the common low-octave estimate.
    candidate_threshold = max(voiced_threshold, 0.88 * confidence)
    candidate_positions: list[int] = []
    for position, value in enumerate(search):
        left = search[position - 1] if position > 0 else -np.inf
        right = (
            search[position + 1]
            if position + 1 < search.size
            else -np.inf
        )
        if value >= candidate_threshold and value >= left and value >= right:
            candidate_positions.append(position)
    chosen_position = (
        min(candidate_positions) if candidate_positions else relative_index
    )
    lag = min_lag + chosen_position
    f0 = sample_rate / float(lag)
    if not f0_min <= f0 <= f0_max:
        return 0.0, False
    return float(f0), True


def analyze_audio(
    path: str | Path, config: GenerationConfig
) -> AudioFeatures:
    config.validate()
    samples, sample_rate = read_audio(path)
    frame_size = min(config.frame_size, max(32, samples.size))
    hop = config.hop_samples
    starts = np.arange(0, samples.size, hop, dtype=np.int64)
    frame_count = int(starts.size)
    rms = np.zeros(frame_count, dtype=np.float64)
    energy = np.zeros(frame_count, dtype=np.float64)
    peak = np.zeros(frame_count, dtype=np.float64)
    f0 = np.zeros(frame_count, dtype=np.float64)
    voiced = np.zeros(frame_count, dtype=bool)
    high_energy = np.zeros(frame_count, dtype=bool)

    for index, start in enumerate(starts):
        end = min(start + frame_size, samples.size)
        frame = samples[start:end]
        if frame.size == 0:
            continue
        mean_square = float(np.mean(np.square(frame)))
        energy[index] = mean_square
        rms[index] = float(np.sqrt(mean_square))
        peak[index] = float(np.max(np.abs(frame)))
        pitch, is_voiced = _frame_pitch(
            frame,
            sample_rate,
            config.f0_min,
            config.f0_max,
            config.voiced_threshold,
        )
        f0[index] = pitch
        voiced[index] = is_voiced

    f0, octave_corrections = correct_octave_jumps(
        f0, voiced, config.f0_min, config.f0_max
    )
    high_energy = (rms >= config.high_energy_threshold) | (
        (peak >= config.high_peak_threshold) & (rms >= 0.30)
    )

    whole_silent = bool(np.max(rms) <= config.silence_threshold)
    if whole_silent:
        silent = np.ones(frame_count, dtype=bool)
    else:
        silent = rms <= config.silence_threshold
    voiced &= ~silent
    f0[silent | ~voiced] = 0.0

    return AudioFeatures(
        samples=samples,
        sample_rate=sample_rate,
        frame_size=frame_size,
        hop_samples=hop,
        starts=starts,
        rms=rms,
        energy=energy,
        peak=peak,
        f0_hz=f0,
        voiced=voiced,
        silent=silent,
        high_energy=high_energy,
        octave_corrections=octave_corrections,
        duration_sec=samples.size / sample_rate,
    )


def audio_summary(features: AudioFeatures) -> dict[str, Any]:
    voiced_values = features.f0_hz[features.voiced]
    return {
        "sample_rate": features.sample_rate,
        "duration_sec": round(features.duration_sec, 6),
        "frame_count": features.frame_count,
        "frames_per_second": round(features.frames_per_second, 6),
        "voiced_frame_count": int(np.count_nonzero(features.voiced)),
        "silent_frame_count": int(np.count_nonzero(features.silent)),
        "clipped_frame_count": int(np.count_nonzero(features.high_energy)),
        "octave_corrections": features.octave_corrections,
        "mean_f0_hz": (
            round(float(np.mean(voiced_values)), 6) if voiced_values.size else 0.0
        ),
        "max_rms": round(float(np.max(features.rms)), 6),
        "max_peak": round(float(np.max(features.peak)), 6),
    }
