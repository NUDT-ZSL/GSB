"""Audio pulse detection, cross-correlation, clock fitting and resampling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class Pulse:
    sample: int
    time_s: float
    amplitude: float
    secondary_amplitude: float
    echo_delay_s: float
    main_peak_confidence: float


@dataclass
class EventMatch:
    camera_a_sample: int
    camera_b_sample: int
    camera_a_time_s: float
    camera_b_time_s: float
    xcorr_coefficient: float


def _moving_peak_envelope(audio: np.ndarray, window: int) -> np.ndarray:
    values = np.abs(audio)
    if window <= 1:
        return values
    kernel = np.ones(window, dtype=np.float64) / window
    return np.convolve(values, kernel, mode="same")


def detect_clap_pulses(
    audio: np.ndarray,
    sample_rate: int,
    *,
    threshold_ratio: float = 0.32,
    refractory_s: float = 0.16,
    max_events: int | None = None,
    min_main_confidence: float = 0.15,
) -> list[Pulse]:
    """Detect primary clap peaks while suppressing nearby echo copies."""

    window = max(1, int(0.004 * sample_rate))
    envelope = _moving_peak_envelope(audio, window)
    maximum = float(np.max(envelope))
    if maximum < 0.02:
        return []
    threshold = threshold_ratio * maximum
    candidates = np.flatnonzero(envelope > threshold)
    if candidates.size == 0:
        return []

    # Local maxima only.  Sorting by strength before applying the refractory
    # interval chooses the main clap over a delayed echo.
    local = []
    for index in candidates:
        if index == 0 or index + 1 >= envelope.size:
            continue
        if envelope[index] >= envelope[index - 1] and envelope[index] >= envelope[index + 1]:
            local.append(int(index))
    local.sort(key=lambda index: float(envelope[index]), reverse=True)

    selected: list[int] = []
    refractory = int(refractory_s * sample_rate)
    for index in local:
        if all(abs(index - other) >= refractory for other in selected):
            selected.append(index)
            if max_events is not None and len(selected) >= max_events:
                break
    selected.sort()

    pulses: list[Pulse] = []
    search_radius = int(0.14 * sample_rate)
    exclusion = int(0.012 * sample_rate)
    for index in selected:
        start = max(0, index - search_radius)
        end = min(audio.size, index + search_radius + 1)
        region = envelope[start:end].copy()
        local_peak = index - start
        region[
            max(0, local_peak - exclusion) : min(region.size, local_peak + exclusion + 1)
        ] = 0.0
        secondary_index = int(np.argmax(region))
        secondary = float(region[secondary_index])
        primary = float(envelope[index])
        secondary_time = (start + secondary_index) / sample_rate
        primary_time = index / sample_rate
        echo_delay = secondary_time - primary_time
        if abs(echo_delay) < 0.012:
            echo_delay = 0.0
        confidence = max(0.0, min(1.0, (primary - secondary) / max(primary, 1e-12)))
        pulse = Pulse(
            sample=int(index),
            time_s=primary_time,
            amplitude=primary,
            secondary_amplitude=secondary,
            echo_delay_s=float(echo_delay),
            main_peak_confidence=float(confidence),
        )
        if confidence >= min_main_confidence:
            pulses.append(pulse)
    return pulses


def normalized_xcorr_coefficient(
    template: np.ndarray, target: np.ndarray
) -> tuple[float, int]:
    """Return maximum normalized correlation and its lag in samples."""

    if template.size < 8 or target.size < 8:
        return 0.0, 0
    template = np.asarray(template, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)
    template = template - float(np.mean(template))
    target = target - float(np.mean(target))
    template_energy = float(np.sum(template * template))
    target_energy = float(np.sum(target * target))
    if template_energy <= 1e-12 or target_energy <= 1e-12:
        return 0.0, 0
    correlation = np.correlate(target, template, mode="full")
    peak_index = int(np.argmax(np.abs(correlation)))
    peak = float(np.abs(correlation[peak_index]))
    coefficient = peak / np.sqrt(template_energy * target_energy)
    lag = peak_index - (template.size - 1)
    return float(min(1.0, max(0.0, coefficient))), int(lag)


def pair_events(
    audio_a: np.ndarray,
    audio_b: np.ndarray,
    pulses_a: list[Pulse],
    pulses_b: list[Pulse],
    sample_rate: int,
    *,
    maximum_skew_s: float = 0.45,
    snippet_half_width_s: float = 0.040,
) -> list[EventMatch]:
    """Pair clap events by choosing the highest cross-correlation candidate."""

    half_width = int(snippet_half_width_s * sample_rate)
    search = int(0.075 * sample_rate)
    maximum_skew = int(maximum_skew_s * sample_rate)
    unused = set(range(len(pulses_b)))
    matches: list[EventMatch] = []

    for pulse_a in pulses_a:
        candidates = []
        for index in unused:
            pulse_b = pulses_b[index]
            skew = abs(pulse_b.sample - pulse_a.sample)
            if skew <= maximum_skew:
                candidates.append((skew, index, pulse_b))
        if not candidates:
            continue
        # Prefer temporally plausible near candidates, then score a small
        # waveform window with normalized cross-correlation.
        candidates.sort(key=lambda item: item[0])
        best: tuple[float, int, Pulse, int] | None = None
        for _, index, pulse_b in candidates[:4]:
            a0 = pulse_a.sample - half_width
            a1 = pulse_a.sample + half_width
            b0 = pulse_b.sample - half_width - search
            b1 = pulse_b.sample + half_width + search
            if a0 < 0 or b0 < 0 or a1 > audio_a.size or b1 > audio_b.size:
                continue
            coefficient, lag = normalized_xcorr_coefficient(
                audio_a[a0:a1], audio_b[b0:b1]
            )
            score = coefficient - 0.00002 * abs(pulse_b.sample - pulse_a.sample)
            if best is None or score > best[0]:
                best = (score, index, pulse_b, lag)
        if best is None:
            continue
        score, index, pulse_b, lag = best
        unused.remove(index)
        refined_b = pulse_b.sample + lag - search
        # A parabolic peak correction gives a sub-sample event time.
        template = audio_a[pulse_a.sample - half_width : pulse_a.sample + half_width]
        target = audio_b[
            pulse_b.sample - half_width - search : pulse_b.sample + half_width + search
        ]
        template = template - float(np.mean(template))
        target = target - float(np.mean(target))
        correlation = np.correlate(target, template, mode="full")
        peak_index = int(np.argmax(np.abs(correlation)))
        if 0 < peak_index < correlation.size - 1:
            left = abs(float(correlation[peak_index - 1]))
            centre = abs(float(correlation[peak_index]))
            right = abs(float(correlation[peak_index + 1]))
            denominator = left - 2.0 * centre + right
            if abs(denominator) > 1e-12:
                fractional = 0.5 * (left - right) / denominator
                refined_b += float(np.clip(fractional, -0.5, 0.5))
        matches.append(
            EventMatch(
                camera_a_sample=pulse_a.sample,
                camera_b_sample=pulse_b.sample,
                camera_a_time_s=pulse_a.time_s,
                camera_b_time_s=refined_b / sample_rate,
                xcorr_coefficient=float(score),
            )
        )
    return matches


def fit_first_order(
    x: np.ndarray, y: np.ndarray, *, residual_tolerance_s: float = 0.0025
) -> dict[str, Any]:
    """Fit y = intercept + slope*x with one robust outlier-rejection pass."""

    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    if x.size < 2:
        return {
            "valid": False,
            "reason": "need at least two events",
            "event_count": int(x.size),
        }
    slope, intercept = np.polyfit(x, y, 1)
    prediction = intercept + slope * x
    residual = y - prediction
    keep = np.ones(x.size, dtype=bool)
    if x.size >= 3:
        keep = np.abs(residual) <= residual_tolerance_s
        if int(np.sum(keep)) >= 2:
            slope, intercept = np.polyfit(x[keep], y[keep], 1)
            prediction = intercept + slope * x
            residual = y - prediction
        else:
            keep = np.ones(x.size, dtype=bool)
    rms = float(np.sqrt(np.mean(residual[keep] ** 2)))
    return {
        "valid": True,
        "intercept_s": float(intercept),
        "slope": float(slope),
        "drift_ppm": float((slope - 1.0) * 1e6),
        "event_count": int(x.size),
        "used_event_count": int(np.sum(keep)),
        "residual_rms_ms": rms * 1e3,
        "residual_max_abs_ms": float(np.max(np.abs(residual[keep]))) * 1e3,
        "residuals_ms": [float(value * 1e3) for value in residual],
    }


def _lanczos_interpolate(
    source: np.ndarray,
    positions: np.ndarray,
    *,
    half_width: int = 4,
) -> np.ndarray:
    """Fractional-delay resampling with an 8-tap Lanczos kernel."""

    positions = np.asarray(positions, dtype=np.float64)
    output = np.zeros(positions.shape, dtype=np.float64)
    base = np.floor(positions).astype(np.int64)
    for offset in range(-half_width + 1, half_width + 1):
        index = base + offset
        delta = positions - index
        kernel = np.sinc(delta) * np.sinc(delta / half_width)
        valid = (index >= 0) & (index < source.size)
        output[valid] += source[index[valid]] * kernel[valid]
    return output


def resample_to_unified(
    audio: np.ndarray,
    sample_rate: int,
    offset_s: float,
    rate: float,
    duration_s: float,
    *,
    start_tick: int | None = None,
    end_tick: int | None = None,
) -> np.ndarray:
    """Map one camera's local audio onto the unified integer sample ticks."""

    if start_tick is None:
        start_tick = 0
    if end_tick is None:
        end_tick = int(round(duration_s * sample_rate))
    ticks = np.arange(start_tick, end_tick, dtype=np.float64)
    global_time = ticks / sample_rate
    local_positions = ((global_time - offset_s) / rate) * sample_rate
    return _lanczos_interpolate(audio, local_positions)


def estimate_pulse_sync_error(
    resampled: np.ndarray,
    sample_rate: int,
    source_pulse_times_local_s: list[float],
    offset_s: float,
    rate: float,
    *,
    search_radius_s: float = 0.035,
) -> dict[str, Any]:
    """Verify that resampled clap peaks land at the estimated unified positions."""

    pulses = detect_clap_pulses(resampled, sample_rate, refractory_s=0.16)
    errors_ms: list[float] = []
    matched: list[dict[str, Any]] = []
    used: set[int] = set()
    for local_time in source_pulse_times_local_s:
        expected_s = offset_s + rate * local_time
        expected_sample = expected_s * sample_rate
        candidate = None
        candidate_index = None
        candidate_distance = None
        for index, pulse in enumerate(pulses):
            if index in used:
                continue
            distance = abs(pulse.sample - expected_sample)
            if distance <= search_radius_s * sample_rate:
                if candidate is None or distance < candidate_distance:
                    candidate = pulse
                    candidate_index = index
                    candidate_distance = distance
        if candidate is None:
            errors_ms.append(float("nan"))
            matched.append(
                {
                    "source_pulse_local_s": float(local_time),
                    "expected_unified_s": float(expected_s),
                    "detected_unified_s": None,
                    "error_ms": None,
                    "matched": False,
                }
            )
            continue
        used.add(int(candidate_index))
        error_ms = (candidate.time_s - expected_s) * 1e3
        errors_ms.append(error_ms)
        matched.append(
            {
                "source_pulse_local_s": float(local_time),
                "expected_unified_s": float(expected_s),
                "detected_unified_s": float(candidate.time_s),
                "error_ms": float(error_ms),
                "matched": True,
            }
        )
    finite = [value for value in errors_ms if np.isfinite(value)]
    return {
        "matched_events": len(finite),
        "total_events": len(source_pulse_times_local_s),
        "max_abs_error_ms": float(max(abs(value) for value in finite)) if finite else None,
        "rms_error_ms": float(np.sqrt(np.mean(np.square(finite)))) if finite else None,
        "events": matched,
    }
