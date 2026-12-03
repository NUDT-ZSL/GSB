"""Deterministic spectral, pitch, harmonic and formant analysis."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np


EPS = 1.0e-12


@dataclass
class FrameData:
    rel_time_s: float
    abs_time_s: float
    rms: float
    f0_hz: float | None
    confidence: float
    voiced: bool
    cents_from_target: float | None
    spectrum: np.ndarray


def make_window(length: int, kind: str) -> np.ndarray:
    if kind == "hann":
        return np.hanning(length)
    if kind == "hamming":
        return np.hamming(length)
    if kind == "rectangular":
        return np.ones(length)
    raise ValueError(f"未知窗函数: {kind}")


def split_note_frames(
    signal: np.ndarray,
    sample_rate: int,
    start_s: float,
    end_s: float,
    frame_length: int,
    hop: int,
) -> tuple[list[np.ndarray], list[float], list[float]]:
    """Return frames, note-relative centre times and absolute centre times."""

    start_index = int(round(start_s * sample_rate))
    end_index = int(round(end_s * sample_rate))
    start_index = max(0, start_index)
    end_index = min(len(signal), end_index)
    if end_index <= start_index:
        return [], [], []

    frames: list[np.ndarray] = []
    rel_times: list[float] = []
    abs_times: list[float] = []
    if end_index - start_index >= frame_length:
        for frame_start in range(start_index, end_index - frame_length + 1, hop):
            frame_end = frame_start + frame_length
            frames.append(signal[frame_start:frame_end])
            centre = (frame_start + frame_end) * 0.5 / sample_rate
            rel_times.append(centre - start_s)
            abs_times.append(centre)
    else:
        segment = signal[start_index:end_index]
        padded = np.zeros(frame_length, dtype=np.float64)
        padded[: len(segment)] = segment
        frames.append(padded)
        centre = (start_s + end_s) * 0.5
        rel_times.append(centre - start_s)
        abs_times.append(centre)
    return frames, rel_times, abs_times


def amplitude_spectrum(frame: np.ndarray, sample_rate: int, window: np.ndarray) -> np.ndarray:
    spectrum = np.fft.rfft(frame * window)
    scale = max(float(np.sum(window)), EPS)
    return np.abs(spectrum) * 2.0 / scale


def estimate_f0_autocorrelation(
    frame: np.ndarray,
    sample_rate: int,
    config: dict[str, Any],
    target_hz: float,
    spectrum: np.ndarray | None = None,
    window: np.ndarray | None = None,
) -> tuple[float | None, float]:
    """Estimate f0 from normalised autocorrelation plus parabolic interpolation."""

    frame_length = len(frame)
    min_rms = float(config["frame"]["min_rms"])
    centred = np.asarray(frame, dtype=np.float64) - float(np.mean(frame))
    rms = float(np.sqrt(np.mean(centred * centred)))
    if rms < min_rms:
        return None, 0.0

    if spectrum is None:
        if window is None:
            window = np.hanning(frame_length)
        spectrum = np.fft.rfft(centred * window)
    power = np.abs(spectrum) ** 2
    autocorrelation = np.fft.irfft(power, n=frame_length)
    if autocorrelation[0] <= EPS:
        return None, 0.0
    autocorrelation = autocorrelation / autocorrelation[0]

    f0_config = config["f0"]
    min_hz = float(f0_config["min_hz"])
    max_hz = min(float(f0_config["max_hz"]), sample_rate * 0.45)
    min_lag = max(2, int(np.floor(sample_rate / max_hz)))
    max_lag = min(frame_length - 2, int(np.ceil(sample_rate / min_hz)))
    if max_lag <= min_lag:
        return None, 0.0

    lag_slice = autocorrelation[min_lag : max_lag + 1]
    local_maxima = np.flatnonzero(
        (lag_slice[1:-1] >= lag_slice[:-2])
        & (lag_slice[1:-1] > lag_slice[2:])
    ) + 1
    if len(local_maxima) == 0:
        return None, 0.0

    peak_values = lag_slice[local_maxima]
    floor = max(
        float(f0_config["clarity_threshold"]),
        float(np.max(peak_values)) * float(f0_config["autocorrelation_octave_guard"]),
    )
    candidates = local_maxima[peak_values >= floor]
    if len(candidates) == 0:
        return None, 0.0

    def score(lag_index: int) -> float:
        frequency = sample_rate / (lag_index + min_lag)
        octave_distance = abs(np.log2(max(frequency, EPS) / max(target_hz, EPS)))
        clarity = float(autocorrelation[lag_index + min_lag])
        # The target only breaks octave ambiguity; periodicity still dominates.
        return clarity - min(octave_distance, 2.0) * 0.08

    selected = max((int(index) for index in candidates), key=score)
    peak_index = selected + min_lag
    clarity = float(autocorrelation[peak_index])
    if clarity < float(f0_config["clarity_threshold"]):
        return None, clarity

    shift = 0.0
    left = float(autocorrelation[peak_index - 1])
    centre = float(autocorrelation[peak_index])
    right = float(autocorrelation[peak_index + 1])
    denominator = left - 2.0 * centre + right
    if abs(denominator) > EPS:
        candidate_shift = 0.5 * (left - right) / denominator
        if -0.5 <= candidate_shift <= 0.5:
            shift = candidate_shift
    lag = peak_index + shift
    if lag <= 0:
        return None, clarity
    return float(sample_rate / lag), clarity


def harmonic_amplitudes(
    spectrum: np.ndarray,
    sample_rate: int,
    f0_hz: float,
    config: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    """Measure harmonic amplitudes by peak search around each integer multiple."""

    if f0_hz <= 0:
        return np.array([]), np.array([])
    frequency_axis = np.fft.rfftfreq((len(spectrum) - 1) * 2, 1.0 / sample_rate)
    max_harmonics = int(config["max_harmonics"])
    nyquist = sample_rate * 0.5
    search = min(
        max(
            float(config["search_fraction_of_f0"]) * f0_hz,
            float(config["min_search_hz"]),
        ),
        float(config["max_search_hz"]),
    )
    amplitudes: list[float] = []
    frequencies: list[float] = []
    for harmonic in range(1, max_harmonics + 1):
        nominal = harmonic * f0_hz
        if nominal >= nyquist * 0.98:
            break
        lower = max(0.0, nominal - search)
        upper = min(nyquist, nominal + search)
        indices = np.flatnonzero(
            (frequency_axis >= lower) & (frequency_axis <= upper)
        )
        if len(indices) == 0:
            amplitudes.append(EPS)
            frequencies.append(nominal)
            continue
        local = spectrum[indices]
        local_index = int(indices[int(np.argmax(local))])
        amplitudes.append(float(max(spectrum[local_index], EPS)))
        frequencies.append(float(frequency_axis[local_index]))
    return np.asarray(amplitudes), np.asarray(frequencies)


def harmonic_features(
    spectra: Iterable[np.ndarray],
    sample_rate: int,
    mean_f0_hz: float,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Build a normalised harmonic envelope and fitted attenuation metrics."""

    amplitudes_by_frame = []
    for spectrum in spectra:
        amplitudes, frequencies = harmonic_amplitudes(
            spectrum, sample_rate, mean_f0_hz, config
        )
        if len(amplitudes) > 0 and amplitudes[0] > EPS:
            amplitudes_by_frame.append(amplitudes / amplitudes[0])
    if len(amplitudes_by_frame) == 0:
        return {
            "success": False,
            "harmonic_numbers": [],
            "envelope_relative_to_fundamental": [],
            "envelope_db_relative_to_fundamental": [],
            "frequencies_hz": [],
        }

    minimum_length = min(len(item) for item in amplitudes_by_frame)
    envelope = np.median(
        np.vstack([item[:minimum_length] for item in amplitudes_by_frame]), axis=0
    )
    envelope = np.maximum(envelope, EPS)
    harmonic_numbers = np.arange(1, minimum_length + 1, dtype=int)
    dB = 20.0 * np.log10(envelope)
    floor_db = float(config["floor_db"])
    dB = np.maximum(dB, floor_db)

    relative_floor_db = (
        float(dB[0]) - float(config["relative_dynamic_range_db"])
    )
    usable_threshold = max(floor_db + 0.5, relative_floor_db)
    usable = np.flatnonzero(dB > usable_threshold)
    if len(usable) < 2:
        slope = float("nan")
    else:
        slope, _ = np.polyfit(
            harmonic_numbers[usable].astype(np.float64),
            dB[usable],
            deg=1,
        )

    upper_start = int(config["upper_harmonic_start"])
    fundamental_energy = float(np.sum(envelope[0 : max(1, upper_start - 1)] ** 2))
    upper_energy = float(np.sum(envelope[upper_start - 1 :] ** 2))
    high_to_low_db = 10.0 * np.log10(max(upper_energy, EPS) / max(fundamental_energy, EPS))

    harmonic_frequencies = harmonic_numbers.astype(np.float64) * mean_f0_hz
    centroid = float(
        np.sum(harmonic_frequencies * envelope) / max(np.sum(envelope), EPS)
    )
    return {
        "success": bool(bool(np.isfinite(slope)) and len(usable) >= 2),
        "harmonic_numbers": harmonic_numbers.tolist(),
        "frequencies_hz": [round(float(value), 6) for value in harmonic_frequencies],
        "envelope_relative_to_fundamental": [
            round(float(value), 8) for value in envelope
        ],
        "envelope_db_relative_to_fundamental": [
            round(float(value), 6) for value in dB
        ],
        "slope_db_per_harmonic": round(float(slope), 8) if np.isfinite(slope) else None,
        "decay_magnitude_db_per_harmonic": (
            round(float(-slope), 8) if np.isfinite(slope) else None
        ),
        "high_to_low_harmonic_energy_db": round(float(high_to_low_db), 6),
        "brightness_spectral_centroid_hz": round(centroid, 6),
        "usable_harmonic_count": int(len(usable)),
    }


def average_log_spectrum(spectra: Iterable[np.ndarray]) -> np.ndarray:
    spectra_list = list(spectra)
    if not spectra_list:
        raise ValueError("没有可用于平均的频谱")
    mean_amplitude = np.mean(
        np.vstack([np.maximum(item, EPS) for item in spectra_list]), axis=0
    )
    return 20.0 * np.log10(np.maximum(mean_amplitude, EPS))


def cepstral_envelope(
    log_spectrum: np.ndarray,
    sample_rate: int,
    lifter_ms: float,
) -> np.ndarray:
    """Low-quefrency cepstral liftering for a smooth spectral envelope."""

    if len(log_spectrum) < 8:
        return log_spectrum.copy()
    fft_length = (len(log_spectrum) - 1) * 2
    cepstrum = np.fft.irfft(log_spectrum, n=fft_length)
    keep = max(1, int(round(float(lifter_ms) * 1.0e-3 * sample_rate)))
    lifter = np.zeros(fft_length, dtype=np.float64)
    lifter[: keep + 1] = 1.0
    if keep > 0:
        lifter[-keep:] = 1.0
    smoothed_full = np.fft.rfft(cepstrum * lifter).real
    return smoothed_full[: len(log_spectrum)]


def _parabolic_peak(values: np.ndarray, index: int) -> tuple[float, float]:
    if index <= 0 or index >= len(values) - 1:
        return float(index), float(values[index])
    left = float(values[index - 1])
    centre = float(values[index])
    right = float(values[index + 1])
    denominator = left - 2.0 * centre + right
    shift = 0.0
    if abs(denominator) > EPS:
        candidate = 0.5 * (left - right) / denominator
        if -0.5 <= candidate <= 0.5:
            shift = candidate
    height = centre - 0.25 * (left - right) * shift
    return float(index + shift), height


def _crossing_hz(
    grid: np.ndarray,
    values: np.ndarray,
    peak_index: int,
    level: float,
    direction: int,
    stop_index: int,
) -> float:
    index = peak_index
    while index != stop_index:
        next_index = index + direction
        if values[next_index] <= level:
            difference = values[index] - values[next_index]
            fraction = 0.0 if abs(difference) <= EPS else (values[index] - level) / difference
            fraction = float(np.clip(fraction, 0.0, 1.0))
            return float(grid[index] + fraction * (grid[next_index] - grid[index]))
        index = next_index
    return float(grid[stop_index])


def estimate_formants(
    mean_log_spectrum: np.ndarray,
    sample_rate: int,
    config: dict[str, Any],
    f0_hz: float | None = None,
) -> list[dict[str, float]] | None:
    """Track the first three resonance peaks on a declared frequency grid."""

    original_frequencies = np.fft.rfftfreq(
        (len(mean_log_spectrum) - 1) * 2, 1.0 / sample_rate
    )
    working_log_spectrum = mean_log_spectrum.copy()
    if f0_hz is not None and f0_hz > 0:
        notch_width = max(
            float(config["harmonic_notch_min_hz"]),
            float(config["harmonic_notch_fraction_of_f0"]) * float(f0_hz),
        )
        maximum_harmonic = int(
            (sample_rate * 0.5 - notch_width) // float(f0_hz)
        )
        for harmonic in range(1, maximum_harmonic + 1):
            harmonic_hz = harmonic * float(f0_hz)
            indices = np.flatnonzero(
                np.abs(original_frequencies - harmonic_hz) <= notch_width
            )
            working_log_spectrum[indices] = np.nan
        good = np.flatnonzero(np.isfinite(working_log_spectrum))
        if len(good) >= 4:
            working_log_spectrum = np.interp(
                np.arange(len(working_log_spectrum)),
                good,
                working_log_spectrum[good],
            )
    smoothed = cepstral_envelope(
        working_log_spectrum,
        sample_rate,
        float(config["lifter_ms"]),
    )

    grid_min = float(config["grid_min_hz"])
    grid_max = min(float(config["grid_max_hz"]), sample_rate * 0.48)
    step = float(config["grid_step_hz"])
    grid = np.arange(grid_min, grid_max + step * 0.5, step)
    envelope = np.interp(grid, original_frequencies, smoothed)

    candidates: list[dict[str, float]] = []
    spacing_bins = max(1, int(round(float(config["min_peak_spacing_hz"]) / step)))
    for index in range(1, len(envelope) - 1):
        if envelope[index] <= envelope[index - 1] or envelope[index] < envelope[index + 1]:
            continue
        if any(abs(index - int(item["index"])) < spacing_bins for item in candidates):
            continue
        span_hz = float(config["peak_search_span_hz"])
        span_bins = max(2, int(round(span_hz / step)))
        left_bound = max(0, index - span_bins)
        right_bound = min(len(envelope) - 1, index + span_bins)
        left_base = float(np.min(envelope[left_bound:index]))
        right_base = float(np.min(envelope[index + 1 : right_bound + 1]))
        prominence = float(envelope[index]) - max(left_base, right_base)
        if prominence < float(config["min_peak_prominence_db"]):
            continue
        peak_position, peak_height = _parabolic_peak(envelope, index)
        candidates.append(
            {
                "index": float(index),
                "grid_position": peak_position,
                "frequency_hz": float(grid_min + peak_position * step),
                "height_db": peak_height,
                "prominence_db": prominence,
            }
        )

    # Merge candidates that ended up closer than the declared peak spacing.
    by_prominence = sorted(
        candidates, key=lambda item: (-item["prominence_db"], item["frequency_hz"])
    )
    selected: list[dict[str, float]] = []
    for candidate in by_prominence:
        if all(
            abs(candidate["frequency_hz"] - existing["frequency_hz"])
            >= float(config["min_peak_spacing_hz"])
            for existing in selected
        ):
            selected.append(candidate)
        if len(selected) >= int(config["required_peaks"]):
            break
    if len(selected) < int(config["required_peaks"]):
        return None

    selected.sort(key=lambda item: item["frequency_hz"])
    result: list[dict[str, float]] = []
    for rank, candidate in enumerate(selected[: int(config["required_peaks"])], start=1):
        index = int(round(candidate["index"]))
        half_power = candidate["height_db"] - 3.0
        left_bound = max(0, index - int(round(float(config["peak_search_span_hz"]) / step)))
        right_bound = min(
            len(envelope) - 1,
            index + int(round(float(config["peak_search_span_hz"]) / step)),
        )
        left_hz = _crossing_hz(grid, envelope, index, half_power, -1, left_bound)
        right_hz = _crossing_hz(grid, envelope, index, half_power, 1, right_bound)
        bandwidth = right_hz - left_hz
        bandwidth = float(
            np.clip(
                bandwidth,
                float(config["min_bandwidth_hz"]),
                float(config["max_bandwidth_hz"]),
            )
        )
        result.append(
            {
                "rank": rank,
                "frequency_hz": round(float(candidate["frequency_hz"]), 6),
                "bandwidth_hz": round(float(bandwidth), 6),
                "prominence_db": round(float(candidate["prominence_db"]), 6),
            }
        )
    return result


def spectral_centroid(
    spectrum: np.ndarray,
    sample_rate: int,
    min_hz: float = 40.0,
    max_hz: float | None = None,
) -> float:
    frequencies = np.fft.rfftfreq((len(spectrum) - 1) * 2, 1.0 / sample_rate)
    upper = sample_rate * 0.48 if max_hz is None else min(max_hz, sample_rate * 0.48)
    mask = (frequencies >= min_hz) & (frequencies <= upper)
    weighted = frequencies[mask] * spectrum[mask]
    total = float(np.sum(spectrum[mask]))
    if total <= EPS:
        return float("nan")
    return float(np.sum(weighted) / total)
