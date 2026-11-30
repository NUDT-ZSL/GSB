from __future__ import annotations

import io
import math
import wave
from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import (
    F0_MAX_HZ,
    F0_MIN_HZ,
    FRAME_HOP_MS,
    FRAME_LENGTH_MS,
    N_MELS,
    SUPPORTED_SAMPLE_RATES,
)
from .errors import InvalidAudioError, UnsupportedSampleRateError


EPS = 1e-10


@dataclass
class WavData:
    samples: np.ndarray
    sample_rate: int
    channels: int
    sample_width: int
    duration_seconds: float
    source_sha256: str


def _decode_pcm(raw: bytes, sample_width: int) -> np.ndarray:
    if sample_width == 1:
        values = np.frombuffer(raw, dtype=np.uint8).astype(np.float64)
        return (values - 128.0) / 128.0
    if sample_width == 2:
        values = np.frombuffer(raw, dtype="<i2").astype(np.float64)
        return values / 32768.0
    if sample_width == 3:
        values = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        signed = values[:, 0] | (values[:, 1] << 8) | (values[:, 2] << 16)
        signed = np.where(signed & 0x800000, signed - 0x1000000, signed)
        return signed.astype(np.float64) / 8388608.0
    if sample_width == 4:
        values = np.frombuffer(raw, dtype="<i4").astype(np.float64)
        return values / 2147483648.0
    raise InvalidAudioError(
        f"unsupported PCM sample width: {sample_width} bytes",
        details={"sample_width": sample_width},
    )


def load_wav(source: bytes | str, *, sha256: str) -> WavData:
    """Read a mono integer-PCM WAV without external audio dependencies."""

    if isinstance(source, str):
        try:
            with open(source, "rb") as handle:
                data = handle.read()
        except OSError as exc:
            raise InvalidAudioError(
                f"cannot read audio file: {exc}", details={"path": source}
            ) from exc
    else:
        data = source

    if not data:
        raise InvalidAudioError("empty audio payload")
    if not data.startswith(b"RIFF") or data[8:12] != b"WAVE":
        raise InvalidAudioError(
            "audio must be a RIFF/WAVE file",
            details={"detected_magic": data[:12].hex()},
        )

    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            channels = wav.getnchannels()
            sample_width = wav.getsampwidth()
            sample_rate = wav.getframerate()
            frame_count = wav.getnframes()
            compression = wav.getcomptype()
            raw = wav.readframes(frame_count)
    except (wave.Error, EOFError) as exc:
        raise InvalidAudioError(f"malformed WAV file: {exc}") from exc

    if compression != "NONE":
        raise InvalidAudioError(
            f"unsupported WAV compression: {compression}",
            details={"compression": compression},
        )
    if channels != 1:
        raise InvalidAudioError(
            "a monaural (single-channel) WAV is required",
            details={"channels": channels},
        )
    if frame_count <= 0:
        raise InvalidAudioError("WAV contains no audio frames")
    if sample_rate not in SUPPORTED_SAMPLE_RATES:
        raise UnsupportedSampleRateError(
            f"unsupported sample rate {sample_rate} Hz; supported: "
            + ", ".join(str(rate) for rate in SUPPORTED_SAMPLE_RATES),
            details={
                "sample_rate": sample_rate,
                "supported_sample_rates": list(SUPPORTED_SAMPLE_RATES),
            },
        )

    samples = _decode_pcm(raw, sample_width)
    if samples.size != frame_count:
        raise InvalidAudioError(
            "WAV frame count does not match decoded sample count",
            details={
                "declared_frames": frame_count,
                "decoded_samples": int(samples.size),
            },
        )
    if not np.all(np.isfinite(samples)):
        raise InvalidAudioError("WAV contains non-finite sample values")

    return WavData(
        samples=np.ascontiguousarray(samples, dtype=np.float64),
        sample_rate=sample_rate,
        channels=channels,
        sample_width=sample_width,
        duration_seconds=frame_count / sample_rate,
        source_sha256=sha256,
    )


@dataclass
class FrameAnalysis:
    sample_rate: int
    frame_length: int
    frame_hop: int
    n_frames: int
    frames: np.ndarray
    energy_db: np.ndarray
    log_mel: np.ndarray
    normalized_mel: np.ndarray
    spectral_flatness: np.ndarray
    f0_hz: np.ndarray
    f0_confidence: np.ndarray
    frame_start_samples: np.ndarray
    frame_end_samples: np.ndarray
    frame_center_samples: np.ndarray

    @property
    def frame_length_ms(self) -> float:
        return self.frame_length / self.sample_rate * 1000.0

    @property
    def frame_hop_ms(self) -> float:
        return self.frame_hop / self.sample_rate * 1000.0


def _mel_filterbank(sample_rate: int, n_fft: int, n_mels: int = N_MELS) -> np.ndarray:
    def hz_to_mel(hz: np.ndarray | float) -> np.ndarray | float:
        return 2595.0 * np.log10(1.0 + np.asarray(hz) / 700.0)

    def mel_to_hz(mel: np.ndarray | float) -> np.ndarray | float:
        return 700.0 * (10.0 ** (np.asarray(mel) / 2595.0) - 1.0)

    low_hz = 40.0
    high_hz = sample_rate / 2.0 - 100.0
    if high_hz <= low_hz:
        raise UnsupportedSampleRateError(
            "sample rate leaves no usable mel band",
            details={"sample_rate": sample_rate},
        )

    mel_points = np.linspace(
        hz_to_mel(low_hz), hz_to_mel(high_hz), n_mels + 2, dtype=np.float64
    )
    hz_points = mel_to_hz(mel_points)
    bins = np.floor((n_fft + 1) * hz_points / sample_rate).astype(int)
    bins = np.clip(bins, 0, n_fft // 2)

    bank = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float64)
    for index in range(n_mels):
        left, center, right = bins[index : index + 3]
        if center <= left:
            center = left + 1
        if right <= center:
            right = center + 1
        right = min(right, n_fft // 2)
        if center >= right:
            continue
        left_ramp = np.arange(left, center, dtype=np.float64)
        right_ramp = np.arange(center, right, dtype=np.float64)
        bank[index, left:center] = (left_ramp - left) / max(center - left, 1)
        bank[index, center:right] = (right - right_ramp) / max(right - center, 1)
        bank[index] = bank[index] / max(bank[index].sum(), EPS)
    return bank


def _frame_signal(samples: np.ndarray, frame_length: int, hop: int) -> np.ndarray:
    length = len(samples)
    if length <= frame_length:
        frame_count = 1
    else:
        frame_count = 1 + int(math.ceil((length - frame_length) / hop))
    required = (frame_count - 1) * hop + frame_length
    padded = np.pad(samples, (0, max(0, required - length)))
    indices = (
        np.arange(frame_count, dtype=np.int64)[:, None] * hop
        + np.arange(frame_length, dtype=np.int64)[None, :]
    )
    return padded[indices]


def _estimate_f0(
    frames: np.ndarray,
    energy_db: np.ndarray,
    sample_rate: int,
) -> tuple[np.ndarray, np.ndarray]:
    frame_count, frame_length = frames.shape
    f0 = np.full(frame_count, np.nan, dtype=np.float64)
    confidence = np.zeros(frame_count, dtype=np.float64)
    n_fft = 1 << int(math.ceil(math.log2(frame_length * 2)))
    hop = 1.0 / sample_rate

    for index, frame in enumerate(frames):
        if energy_db[index] < -65.0:
            continue
        windowed = frame - frame.mean()
        if np.max(np.abs(windowed)) < 1e-5:
            continue
        spectrum = np.fft.rfft(windowed, n=n_fft)
        autocorr = np.fft.irfft(spectrum * np.conj(spectrum), n=n_fft)[:frame_length]
        if autocorr[0] <= EPS:
            continue
        autocorr = autocorr / autocorr[0]
        min_lag = max(2, int(sample_rate / F0_MAX_HZ))
        max_lag = min(frame_length - 2, int(sample_rate / F0_MIN_HZ))
        if max_lag <= min_lag:
            continue
        region = autocorr[min_lag : max_lag + 1]
        peak_offset = int(np.argmax(region))
        peak_lag = min_lag + peak_offset
        peak_value = float(region[peak_offset])
        if peak_value < 0.28:
            continue

        if 1 <= peak_lag < frame_length - 1:
            left = float(autocorr[peak_lag - 1])
            center = float(autocorr[peak_lag])
            right = float(autocorr[peak_lag + 1])
            denominator = left - 2.0 * center + right
            if abs(denominator) > EPS:
                adjusted = peak_lag + 0.5 * (left - right) / denominator
            else:
                adjusted = float(peak_lag)
        else:
            adjusted = float(peak_lag)
        value = sample_rate / max(adjusted * hop * sample_rate, EPS)
        if F0_MIN_HZ <= value <= F0_MAX_HZ:
            f0[index] = value
            confidence[index] = min(1.0, max(0.0, (peak_value - 0.28) / 0.72))
    return f0, confidence


def analyze_frames(
    samples: np.ndarray,
    sample_rate: int,
    *,
    frame_length_ms: float = FRAME_LENGTH_MS,
    frame_hop_ms: float = FRAME_HOP_MS,
) -> FrameAnalysis:
    frame_length = max(2, int(round(sample_rate * frame_length_ms / 1000.0)))
    frame_hop = max(1, int(round(sample_rate * frame_hop_ms / 1000.0)))
    frame_length += frame_length % 2
    frames = _frame_signal(samples, frame_length, frame_hop)
    frame_count = len(frames)

    window = np.hanning(frame_length)
    windowed = frames * window[None, :]
    energy = np.mean(windowed * windowed, axis=1)
    energy_db = 10.0 * np.log10(np.maximum(energy, 1e-12))

    n_fft = 1 << int(math.ceil(math.log2(frame_length)))
    power = np.abs(np.fft.rfft(windowed, n=n_fft, axis=1)) ** 2
    bank = _mel_filterbank(sample_rate, n_fft)
    mel_energy = power @ bank.T
    log_mel = np.log(np.maximum(mel_energy, 1e-10))

    flatness_numerator = np.exp(np.mean(np.log(np.maximum(power[:, 1:], 1e-12)), axis=1))
    flatness_denominator = np.mean(power[:, 1:], axis=1)
    flatness = flatness_numerator / np.maximum(flatness_denominator, 1e-12)

    centered = log_mel - log_mel.mean(axis=1, keepdims=True)
    norm = np.linalg.norm(centered, axis=1, keepdims=True)
    normalized_mel = centered / np.maximum(norm, EPS)
    f0, f0_conf = _estimate_f0(frames, energy_db, sample_rate)

    starts = np.arange(frame_count, dtype=np.int64) * frame_hop
    ends = np.minimum(starts + frame_length, len(samples))
    centers = np.minimum(starts + frame_length // 2, np.maximum(len(samples) - 1, 0))

    return FrameAnalysis(
        sample_rate=sample_rate,
        frame_length=frame_length,
        frame_hop=frame_hop,
        n_frames=frame_count,
        frames=frames,
        energy_db=energy_db,
        log_mel=log_mel,
        normalized_mel=normalized_mel,
        spectral_flatness=flatness,
        f0_hz=f0,
        f0_confidence=f0_conf,
        frame_start_samples=starts,
        frame_end_samples=ends,
        frame_center_samples=centers,
    )


def rolling_percentile(
    values: np.ndarray, *, window_frames: int, percentile: float = 20.0
) -> np.ndarray:
    """Centered sliding-window percentile used for adaptable noise tracking."""

    values = np.asarray(values, dtype=np.float64)
    count = values.size
    if count == 0:
        return values.copy()
    if count <= window_frames:
        return np.full(count, float(np.percentile(values, percentile)))

    result = np.empty(count, dtype=np.float64)
    half = window_frames // 2
    stride = max(1, window_frames // 5)
    anchors = list(range(half, count - half, stride))
    if not anchors or anchors[-1] != count - half - 1:
        anchors.append(count - half - 1)
    anchor_values = []
    anchor_positions = []
    for center in anchors:
        lo = max(0, center - half)
        hi = min(count, center + half + 1)
        anchor_positions.append(center)
        anchor_values.append(float(np.percentile(values[lo:hi], percentile)))
    if anchor_positions[0] != 0:
        anchor_positions.insert(0, 0)
        anchor_values.insert(0, anchor_values[0])
    if anchor_positions[-1] != count - 1:
        anchor_positions.append(count - 1)
        anchor_values.append(anchor_values[-1])
    result[:] = np.interp(
        np.arange(count, dtype=np.float64),
        np.asarray(anchor_positions, dtype=np.float64),
        np.asarray(anchor_values, dtype=np.float64),
    )
    return result


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    if mask.size == 0:
        return []
    padded = np.pad(mask.astype(np.int8), (1, 1))
    changes = np.diff(padded)
    starts = np.flatnonzero(changes == 1)
    ends = np.flatnonzero(changes == -1)
    return [(int(start), int(end)) for start, end in zip(starts, ends)]


def detect_voice_activity(
    analysis: FrameAnalysis,
    *,
    min_speech_frames: int = 4,
    bridge_gap_frames: int = 5,
) -> dict[str, Any]:
    """Adaptive energy VAD with a sliding background-noise estimate.

    The return value always states what kind of signal was observed. In
    particular silence and stationary noise are distinguishable even though
    neither has a valid speech interval.
    """

    energy = analysis.energy_db
    count = energy.size
    if count == 0:
        return {
            "input_classification": "silence",
            "speech_detected": False,
            "speech_segments": [],
            "noise_floor_db": None,
            "threshold_db": None,
            "active_frame_indices": [],
            "speech_sample_count": 0,
            "reason": "empty frame sequence",
        }

    local_noise = rolling_percentile(energy, window_frames=50, percentile=20.0)
    global_floor = float(np.percentile(energy, 15.0))
    floor = np.minimum(local_noise, global_floor + 3.0)
    quiet = energy <= np.percentile(energy, 30.0)
    quiet_values = energy[quiet]
    quiet_std = float(np.std(quiet_values)) if quiet_values.size else 0.0
    margin = max(6.0, min(13.0, 6.0 + 1.8 * quiet_std))
    threshold = floor + margin

    peak = float(np.max(energy))
    median = float(np.median(energy))
    p10, p90 = np.percentile(energy, [10, 90])
    peak_above_floor = peak - float(np.median(floor))
    dynamic_range = float(p90 - p10)
    flatness_median = float(np.median(analysis.spectral_flatness))

    if peak < -70.0:
        classification = "silence"
    elif peak_above_floor < margin and dynamic_range < 4.0:
        classification = "noise_only"
    else:
        classification = "speech"

    raw_mask = (energy > threshold) & (energy > -68.0)
    if classification == "silence":
        raw_mask[:] = False
    elif classification == "noise_only":
        raw_mask[:] = False
    else:
        hf_noise_like = (analysis.spectral_flatness > 0.82) & (energy < threshold + 3.0)
        raw_mask &= ~hf_noise_like

    runs = _runs(raw_mask)
    if bridge_gap_frames > 0 and len(runs) > 1:
        merged = [runs[0]]
        for start, end in runs[1:]:
            if start - merged[-1][1] <= bridge_gap_frames:
                merged[-1] = (merged[-1][0], end)
            else:
                merged.append((start, end))
        runs = merged
    runs = [
        (start, end)
        for start, end in runs
        if end - start >= min_speech_frames
    ]

    speech_frame_indices: list[int] = []
    for start, end in runs:
        speech_frame_indices.extend(range(start, end))

    if not runs:
        if median < -70.0:
            classification = "silence"
        elif flatness_median >= 0.62 and dynamic_range < 5.0:
            classification = "noise_only"
        else:
            classification = "noise_only"

    speech_segments = []
    for index, (start, end) in enumerate(runs):
        sample_start = int(analysis.frame_start_samples[start])
        sample_end = int(analysis.frame_end_samples[end - 1])
        segment_energy = analysis.energy_db[start:end]
        speech_segments.append(
            {
                "index": index,
                "start_frame": int(start),
                "end_frame": int(end),
                "start_sample": sample_start,
                "end_sample": sample_end,
                "start_ms": round(sample_start / analysis.sample_rate * 1000.0, 3),
                "end_ms": round(sample_end / analysis.sample_rate * 1000.0, 3),
                "duration_ms": round(
                    (sample_end - sample_start) / analysis.sample_rate * 1000.0, 3
                ),
                "mean_energy_db": round(float(np.mean(segment_energy)), 3),
            }
        )

    if classification == "speech" and len(runs) == 1:
        single_duration = sum(end - start for start, end in runs) * analysis.frame_hop_ms
        if single_duration <= 1100.0:
            classification = "single_syllable"

    return {
        "input_classification": classification,
        "speech_detected": classification in {"speech", "single_syllable"},
        "speech_segments": speech_segments,
        "noise_floor_db": round(float(np.median(floor)), 3),
        "threshold_db": round(float(np.median(threshold)), 3),
        "energy_peak_db": round(peak, 3),
        "energy_median_db": round(median, 3),
        "dynamic_range_db": round(dynamic_range, 3),
        "spectral_flatness_median": round(flatness_median, 6),
        "active_frame_indices": speech_frame_indices,
        "speech_sample_count": sum(
            segment["end_sample"] - segment["start_sample"]
            for segment in speech_segments
        ),
        "frame_length_samples": analysis.frame_length,
        "frame_hop_samples": analysis.frame_hop,
        "frame_length_ms": round(analysis.frame_length_ms, 3),
        "frame_hop_ms": round(analysis.frame_hop_ms, 3),
        "noise_estimation": "sliding 20th-percentile over 500 ms windows, capped near global 15th percentile",
    }

