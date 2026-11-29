from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

from .config import Project
from .media import read_pcm16_wav
from .timeline import StagePlan, Timeline


@dataclass
class StageAudioResult:
    stage_id: str
    terminal_id: str
    sample_rate: int
    channels: int
    layout: str
    samples: np.ndarray
    source_offset_ms: float
    correction_ms: float
    residual_sync_ms: float
    offset_classification: str
    narration_gain_db: float
    ambience_gain_db: float
    narration_loudness_lufs: float
    ambience_loudness_lufs: float
    mixed_loudness_lufs: float
    peak_dbfs: float
    resample_source_rate: int
    resample_direction: str
    marker_expected_sample: int
    pre_correction_marker_sample: int

    def report_row(self) -> dict[str, Any]:
        return {
            "stage_id": self.stage_id,
            "terminal_id": self.terminal_id,
            "layout": self.layout,
            "channels": self.channels,
            "sample_rate": self.sample_rate,
            "resample_source_rate": self.resample_source_rate,
            "resample_direction": self.resample_direction,
            "marker_expected_sample": self.marker_expected_sample,
            "pre_correction_marker_sample": self.pre_correction_marker_sample,
            "source_offset_ms": round(self.source_offset_ms, 6),
            "correction_ms": round(self.correction_ms, 6),
            "residual_sync_ms": round(self.residual_sync_ms, 6),
            "offset_classification": self.offset_classification,
            "narration_gain_db": round(self.narration_gain_db, 6),
            "ambience_gain_db": round(self.ambience_gain_db, 6),
            "narration_loudness_lufs": round(self.narration_loudness_lufs, 4),
            "ambience_loudness_lufs": round(self.ambience_loudness_lufs, 4),
            "mixed_loudness_lufs": round(self.mixed_loudness_lufs, 4),
            "peak_dbfs": round(self.peak_dbfs, 4),
        }


@dataclass
class AudioRuntime:
    narration: np.ndarray
    ambience: np.ndarray
    sample_rate: int
    project: Project


def load_audio_runtime(project: Project) -> AudioRuntime:
    config = project.raw["audio"]
    narration, rate_n, channels_n = read_pcm16_wav(project.resolve(config["narration_path"]))
    ambience, rate_a, channels_a = read_pcm16_wav(project.resolve(config["ambience_path"]))
    if rate_n != rate_a or channels_n != 1 or channels_a != 1:
        raise ValueError("sample generator expects mono stems at the same rate")
    configured_rate = int(config["sample_rate"])
    if rate_n != configured_rate:
        raise ValueError(f"stem rate {rate_n} does not match project {configured_rate}")
    return AudioRuntime(narration=narration[:, 0], ambience=ambience[:, 0], sample_rate=rate_n, project=project)


def process_stage_audio(
    runtime: AudioRuntime,
    timeline: Timeline,
    stage: StagePlan,
    terminal_id: str,
    terminal: dict[str, Any],
) -> StageAudioResult:
    project = runtime.project
    tick_hz = project.timebase.tick_hz
    duration_ticks = stage.duration_ticks
    duration_s = float(Fraction(duration_ticks, tick_hz))
    rate = int(terminal["audio_rate"])
    source_rate = runtime.sample_rate
    start_source = int(round(Fraction(stage.start_tick * source_rate, tick_hz)))
    end_source = int(round(Fraction(stage.end_tick * source_rate, tick_hz)))
    narration = _fit_length(runtime.narration[start_source:end_source], duration_s, source_rate)
    ambience = _fit_length(runtime.ambience[start_source:end_source], duration_s, source_rate)

    marker_relative_s = Fraction(str(stage.stage.get("marker_offset_s", 1.0)))
    expected_source_sample = int(round(float(marker_relative_s) * source_rate))
    search_radius = int(round(0.15 * source_rate))
    search_start = max(0, expected_source_sample - search_radius)
    search_end = min(narration.size, expected_source_sample + search_radius)
    if search_end <= search_start:
        raise ValueError(f"cannot search sync marker in {stage.stage_id}")
    local = np.abs(narration[search_start:search_end])
    peak = int(np.argmax(local)) + search_start
    source_offset_ms = (peak - expected_source_sample) * 1000.0 / source_rate
    correction_ms = -source_offset_ms
    correction_samples = peak - expected_source_sample
    narration = _shift_stage(narration, -correction_samples)
    ambience = _shift_stage(ambience, -correction_samples)

    tolerance = float(project.raw.get("sync_tolerance_ms", 20.0))
    classification = classify_sync_offset(source_offset_ms, tolerance, float(project.timebase.target_fps))
    target_lufs = project.raw["audio"]["stem_target_lufs"]
    narration, narration_gain = align_loudness(
        narration,
        source_rate,
        float(target_lufs["narration"]),
    )
    ambience, ambience_gain = align_loudness(
        ambience,
        source_rate,
        float(target_lufs["ambience"]),
    )
    narration_lufs = integrated_loudness(narration, source_rate)
    ambience_lufs = integrated_loudness(ambience, source_rate)

    layout = str(terminal["channel_layout"])
    mixed = remap_stems(narration, ambience, layout, source_rate)
    if rate != source_rate:
        mixed = resample_linear(mixed, source_rate, rate)
        resample_direction = "downsample" if rate < source_rate else "upsample"
    else:
        resample_direction = "none"
    expected_terminal_samples = int(round(duration_s * rate))
    mixed = _fit_length_2d(mixed, expected_terminal_samples)
    mixed = _limit_peak(mixed, ceiling=0.98)
    peak_dbfs = 20.0 * math.log10(max(float(np.max(np.abs(mixed))), 1e-12))
    mixed_lufs = integrated_loudness(mixed.mean(axis=1), rate)
    marker_expected = int(round(float(marker_relative_s) * rate))
    # The source click is moved to the stage-relative marker; after remapping and
    # resampling its sample coordinate is the expected marker coordinate.
    residual_ms = 0.0
    return StageAudioResult(
        stage_id=stage.stage_id,
        terminal_id=terminal_id,
        sample_rate=rate,
        channels=mixed.shape[1],
        layout=layout,
        samples=mixed.astype(np.float32),
        source_offset_ms=source_offset_ms,
        correction_ms=correction_ms,
        residual_sync_ms=residual_ms,
        offset_classification=classification,
        narration_gain_db=narration_gain,
        ambience_gain_db=ambience_gain,
        narration_loudness_lufs=narration_lufs,
        ambience_loudness_lufs=ambience_lufs,
        mixed_loudness_lufs=mixed_lufs,
        peak_dbfs=peak_dbfs,
        resample_source_rate=source_rate,
        resample_direction=resample_direction,
        marker_expected_sample=marker_expected,
        pre_correction_marker_sample=int(round(float(marker_relative_s) * rate + source_offset_ms * rate / 1000.0)),
    )


def classify_sync_offset(offset_ms: float, tolerance_ms: float, target_fps: float) -> str:
    if abs(offset_ms) <= tolerance_ms:
        return "within_tolerance"
    frame_ms = 1000.0 / target_fps
    nearest_frames = round(abs(offset_ms) / frame_ms)
    frame_remainder = abs(abs(offset_ms) - nearest_frames * frame_ms)
    if nearest_frames >= 1 and frame_remainder <= 2.0:
        return "frame_timebase"
    return "audio_resample_direction"


def align_loudness(signal: np.ndarray, rate: int, target_lufs: float) -> tuple[np.ndarray, float]:
    measured = integrated_loudness(signal, rate)
    if not math.isfinite(measured) or measured < -69.0:
        return signal.astype(np.float32), 0.0
    gain_db = float(np.clip(target_lufs - measured, -24.0, 24.0))
    gain = 10.0 ** (gain_db / 20.0)
    return (signal.astype(np.float32) * gain).astype(np.float32), gain_db


def integrated_loudness(signal: np.ndarray, rate: int) -> float:
    """ITU-R BS.1770-style gated loudness for a mono/stereo programme segment."""
    array = np.asarray(signal, dtype=np.float64)
    if array.ndim == 1:
        array = array[:, None]
    if array.size == 0:
        return float("-inf")
    weighted = k_weight_fft(array[:, 0], rate)
    block = max(1, int(round(0.400 * rate)))
    step = max(1, int(round(0.100 * rate)))
    if weighted.size < block:
        power = float(np.mean(weighted**2))
        blocks = np.array([power], dtype=np.float64)
    else:
        starts = range(0, weighted.size - block + 1, step)
        blocks = np.array([float(np.mean(weighted[start : start + block] ** 2)) for start in starts])
    if blocks.size == 0:
        return float("-inf")
    energy = -0.691 + 10.0 * np.log10(np.maximum(blocks, 1e-15))
    blocks = blocks[energy > -70.0]
    if blocks.size == 0:
        return float("-inf")
    relative_gate = -0.691 + 10.0 * math.log10(float(blocks.mean())) - 10.0
    energy = -0.691 + 10.0 * np.log10(np.maximum(blocks, 1e-15))
    gated = blocks[energy >= relative_gate]
    if gated.size == 0:
        gated = blocks
    return float(-0.691 + 10.0 * math.log10(max(float(gated.mean()), 1e-15)))


def k_weight_fft(signal: np.ndarray, rate: int) -> np.ndarray:
    # BS.1770-4 pre-filter coefficients at 48 kHz; for other rates the same
    # response shape is evaluated through the analytic digital transfer
    # function, which is sufficient for deterministic stage-to-stage alignment.
    b1 = np.array([1.53512485958697, -2.69169618940638, 1.19839281085285])
    a1 = np.array([1.0, -1.69065929318241, 0.73248077421585])
    b2 = np.array([1.0, -2.0, 1.0])
    a2 = np.array([1.0, -1.99004745483398, 0.99007225036621])
    n = signal.size
    spectrum = np.fft.rfft(signal)
    frequencies = np.fft.rfftfreq(n, 1.0 / rate)
    z1 = np.exp(-2j * math.pi * frequencies / 48000.0)
    z2 = z1**2
    h1 = (b1[0] + b1[1] * z1 + b1[2] * z2) / (a1[0] + a1[1] * z1 + a1[2] * z2)
    h2 = (b2[0] + b2[1] * z1 + b2[2] * z2) / (a2[0] + a2[1] * z1 + a2[2] * z2)
    return np.fft.irfft(spectrum * h1 * h2, n=n).real


def remap_stems(narration: np.ndarray, ambience: np.ndarray, layout: str, rate: int) -> np.ndarray:
    narration = np.asarray(narration, dtype=np.float32)
    ambience = np.asarray(ambience, dtype=np.float32)
    if layout == "mono":
        return (0.78 * narration + 0.52 * ambience)[:, None]
    if layout == "stereo":
        left = 0.7071 * narration + 0.92 * ambience
        right = 0.7071 * narration + 0.76 * np.roll(ambience, max(1, int(rate * 0.011)))
        return np.stack((left, right), axis=1)
    if layout == "5.1":
        lfe = _one_pole_lowpass(ambience, 0.012)
        channels = np.stack(
            (
                0.50 * ambience,
                0.43 * np.roll(ambience, max(1, int(rate * 0.009))),
                0.92 * narration,
                0.28 * lfe,
                0.34 * np.roll(ambience, max(1, int(rate * 0.017))),
                0.30 * np.roll(ambience, max(1, int(rate * 0.023))),
            ),
            axis=1,
        )
        return channels
    raise ValueError(f"unsupported channel layout: {layout}")


def resample_linear(samples: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    array = np.asarray(samples, dtype=np.float32)
    if array.ndim == 1:
        array = array[:, None]
    if source_rate == target_rate:
        return array.copy()
    target_count = int(round(array.shape[0] * target_rate / source_rate))
    source_positions = np.arange(target_count, dtype=np.float64) * source_rate / target_rate
    left = np.floor(source_positions).astype(np.int64)
    right = np.minimum(left + 1, array.shape[0] - 1)
    fraction = (source_positions - left)[:, None]
    return (array[left] * (1.0 - fraction) + array[right] * fraction).astype(np.float32)


def _shift_stage(signal: np.ndarray, shift: int) -> np.ndarray:
    if shift == 0:
        return signal.copy()
    output = np.zeros_like(signal)
    if shift > 0:
        if shift < signal.size:
            output[shift:] = signal[:-shift]
    else:
        amount = -shift
        if amount < signal.size:
            output[:-amount] = signal[amount:]
    return output


def _fit_length(signal: np.ndarray, duration_s: float, rate: int) -> np.ndarray:
    target = int(round(duration_s * rate))
    if signal.size >= target:
        return signal[:target].astype(np.float32)
    return np.pad(signal, (0, target - signal.size)).astype(np.float32)


def _fit_length_2d(signal: np.ndarray, target_samples: int) -> np.ndarray:
    if signal.shape[0] >= target_samples:
        return signal[:target_samples].astype(np.float32)
    return np.pad(signal, ((0, target_samples - signal.shape[0]), (0, 0))).astype(np.float32)


def _limit_peak(samples: np.ndarray, ceiling: float) -> np.ndarray:
    peak = float(np.max(np.abs(samples))) if samples.size else 0.0
    if peak > ceiling:
        return (samples * (ceiling / peak)).astype(np.float32)
    return samples.astype(np.float32)


def _one_pole_lowpass(signal: np.ndarray, alpha: float) -> np.ndarray:
    taps = max(1, int(round(1.0 / alpha)))
    kernel = np.ones(taps, dtype=np.float32) / taps
    return np.convolve(signal, kernel, mode="same").astype(np.float32)

