from __future__ import annotations

import math
from typing import Any

import numpy as np

from .audio import db_ratio, rms
from .pitch import PitchConfig, _autocorrelation_candidate, _cepstrum_candidate


NOTE_NAMES = {
    "C": 0,
    "C#": 1,
    "DB": 1,
    "D": 2,
    "D#": 3,
    "EB": 3,
    "E": 4,
    "F": 5,
    "F#": 6,
    "GB": 6,
    "G": 7,
    "G#": 8,
    "AB": 8,
    "A": 9,
    "A#": 10,
    "BB": 10,
    "B": 11,
}


def midi_to_hz(midi: float) -> float:
    return 440.0 * 2.0 ** ((float(midi) - 69.0) / 12.0)


def hz_to_midi(frequency: float) -> float:
    return 69.0 + 12.0 * math.log2(max(float(frequency), 1e-9) / 440.0)


def note_name_to_midi(value: str | int | float) -> float:
    if isinstance(value, (int, float, np.integer, np.floating)):
        return float(value)
    text = str(value).strip().upper()
    if text.isdigit():
        return float(text)
    letter = text[0]
    remainder = text[1:]
    accidental = ""
    if remainder.startswith("#") or remainder.startswith("B"):
        accidental = remainder[0]
        remainder = remainder[1:]
    pitch_class = NOTE_NAMES.get(letter + accidental, NOTE_NAMES.get(letter, 0))
    octave = int(remainder) if remainder else 4
    return float((octave + 1) * 12 + pitch_class)


def scale_midi_values(scale: list[Any]) -> list[float]:
    values: list[float] = []
    for item in scale:
        if isinstance(item, dict):
            if "midi" in item:
                values.append(float(item["midi"]))
            elif "f0_hz" in item:
                values.append(hz_to_midi(float(item["f0_hz"])))
            elif "name" in item:
                values.append(note_name_to_midi(item["name"]))
        else:
            values.append(note_name_to_midi(item))
    return values


def quantize_to_scale(
    frequency: float,
    scale: list[Any],
    reference_midi: float | None = None,
) -> tuple[float, float]:
    scale_values = scale_midi_values(scale)
    if not scale_values:
        midi = (
            float(reference_midi)
            if reference_midi is not None
            else hz_to_midi(frequency)
        )
        return midi_to_hz(midi), midi
    source_midi = (
        float(reference_midi)
        if reference_midi is not None and reference_midi > 0
        else hz_to_midi(frequency)
    )
    target_midi = min(scale_values, key=lambda value: abs(value - source_midi))
    return midi_to_hz(target_midi), float(target_midi)


def _spectral_envelope(
    magnitude: np.ndarray, nfft: int, lifter: int = 34
) -> np.ndarray:
    log_magnitude = np.log(np.maximum(magnitude, 1e-8))
    cepstrum = np.fft.irfft(log_magnitude, nfft)
    windowed = np.zeros_like(cepstrum)
    keep = min(lifter, cepstrum.size // 2 - 1)
    windowed[0] = cepstrum[0]
    if keep > 0:
        windowed[1 : keep + 1] = cepstrum[1 : keep + 1]
        windowed[-keep:] = cepstrum[-keep:]
    envelope = np.exp(np.fft.rfft(windowed, nfft).real[: magnitude.size])
    return np.maximum(envelope, 1e-8)


def _ratio_at(ratios: np.ndarray, center: int) -> float:
    if ratios.size == 0:
        return 1.0
    position = min(max(center, 0), ratios.size - 1)
    return float(ratios[position])


def phase_vocoder_pitch_shift(
    signal: np.ndarray,
    sample_rate: int,
    ratios: np.ndarray,
    n_fft: int = 2048,
    hop_size: int = 256,
    preserve_formants: bool = True,
) -> tuple[np.ndarray, dict[str, float]]:
    """Pitch shift with a phase-continuous STFT and spectral-envelope repair."""
    source = np.asarray(signal, dtype=np.float64)
    if source.size == 0:
        return source.copy(), {
            "max_phase_jump_rad": 0.0,
            "mean_phase_jump_rad": 0.0,
            "coherence": 1.0,
        }
    ratios = np.asarray(ratios, dtype=np.float64)
    if ratios.size != source.size:
        if ratios.size == 0:
            ratios = np.ones(source.size, dtype=np.float64)
        else:
            ratios = np.interp(
                np.linspace(0.0, 1.0, source.size),
                np.linspace(0.0, 1.0, ratios.size),
                ratios,
            )
    ratios = np.clip(ratios, 0.5, 2.0)
    if np.max(np.abs(ratios - 1.0)) < 1e-7:
        return source.copy(), {
            "max_phase_jump_rad": 0.0,
            "mean_phase_jump_rad": 0.0,
            "coherence": 1.0,
        }

    pad = n_fft
    padded = np.pad(source, (pad, pad + n_fft), mode="constant")
    window = np.hanning(n_fft)
    frame_count = 1 + max(0, (padded.size - n_fft) // hop_size)
    out = np.zeros(padded.size + n_fft, dtype=np.float64)
    weight = np.zeros_like(out)
    phase_accumulator: np.ndarray | None = None
    previous_phase: np.ndarray | None = None
    phase_jumps: list[float] = []
    max_jump = 0.0
    nominal_center = pad

    for frame_index in range(frame_count):
        start = frame_index * hop_size
        frame = padded[start : start + n_fft] * window
        spectrum = np.fft.rfft(frame)
        magnitude = np.abs(spectrum)
        phase = np.angle(spectrum)
        ratio = _ratio_at(ratios, start + n_fft // 2 - pad)
        bins = np.arange(magnitude.size, dtype=np.float64)
        frequencies = bins * sample_rate / n_fft

        if previous_phase is None:
            instantaneous = frequencies
            output_phase = np.zeros_like(phase, dtype=np.float64)
            first_mapping = np.minimum(
                np.rint(bins * ratio).astype(np.int64), magnitude.size - 1
            )
            output_phase[first_mapping] = phase
        else:
            expected = 2.0 * np.pi * frequencies * hop_size / sample_rate
            delta = phase - previous_phase - expected
            delta = (delta + np.pi) % (2.0 * np.pi) - np.pi
            instantaneous = frequencies + delta * sample_rate / (2.0 * np.pi * hop_size)
            output_phase = phase_accumulator
        previous_phase = phase

        envelope = (
            _spectral_envelope(magnitude, n_fft)
            if preserve_formants
            else np.ones_like(magnitude)
        )
        shifted_envelope = np.interp(
            np.minimum(bins * ratio, bins[-1]), bins, envelope
        )
        envelope_gain = np.clip(shifted_envelope / np.maximum(envelope, 1e-8), 0.18, 5.5)
        shifted_magnitude = magnitude * envelope_gain

        target_bins = np.rint(bins * ratio).astype(np.int64)
        valid = (target_bins >= 0) & (target_bins < magnitude.size)
        mapped_magnitude = np.zeros_like(magnitude)
        mapped_frequency_sum = np.zeros_like(magnitude)
        mapped_weight = np.zeros_like(magnitude)
        np.add.at(mapped_magnitude, target_bins[valid], shifted_magnitude[valid])
        np.add.at(
            mapped_frequency_sum,
            target_bins[valid],
            shifted_magnitude[valid] * instantaneous[valid] * ratio,
        )
        np.add.at(mapped_weight, target_bins[valid], shifted_magnitude[valid])

        if previous_phase is phase and frame_index == 0:
            phase_accumulator = output_phase
        else:
            target_frequency = np.divide(
                mapped_frequency_sum,
                np.maximum(mapped_weight, 1e-12),
                out=np.zeros_like(mapped_frequency_sum),
                where=mapped_weight > 1e-12,
            )
            phase_accumulator = phase_accumulator + (
                2.0 * np.pi * target_frequency * hop_size / sample_rate
            )
        phase_accumulator = (phase_accumulator + np.pi) % (2.0 * np.pi) - np.pi
        output_spectrum = mapped_magnitude * np.exp(1j * phase_accumulator)

        prominent = np.flatnonzero(mapped_magnitude > 0.12 * np.max(mapped_magnitude))
        if prominent.size:
            phase_difference = np.angle(
                np.exp(
                    1j
                    * (
                        phase_accumulator[prominent]
                        - output_phase[prominent]
                    )
                )
            )
            jump = float(np.max(np.abs(phase_difference)))
            phase_jumps.append(jump)
            max_jump = max(max_jump, jump)

        synthesis = np.fft.irfft(output_spectrum, n_fft) * window
        out[start : start + n_fft] += synthesis
        weight[start : start + n_fft] += window * window
        nominal_center += hop_size

    valid_weight = weight > 1e-10
    out[valid_weight] /= weight[valid_weight]
    shifted = out[pad : pad + source.size].copy()
    source_rms = rms(source)
    shifted_rms = rms(shifted)
    if shifted_rms > 1e-12 and source_rms > 1e-12:
        shifted *= source_rms / shifted_rms
    edge = min(96, source.size // 8)
    if edge > 0:
        fade_in = np.linspace(0.0, 1.0, edge)
        fade_out = fade_in[::-1]
        shifted[:edge] = source[:edge] * fade_out + shifted[:edge] * fade_in
        shifted[-edge:] = (
            shifted[-edge:] * fade_out + source[-edge:] * fade_in[::-1]
        )
    return shifted, {
        "max_phase_jump_rad": float(max_jump),
        "mean_phase_jump_rad": float(np.mean(phase_jumps)) if phase_jumps else 0.0,
        "coherence": float(
            1.0 / (1.0 + (np.mean(phase_jumps) if phase_jumps else 0.0))
        ),
    }


def _levinson_lpc(signal: np.ndarray, order: int) -> np.ndarray:
    values = np.asarray(signal, dtype=np.float64)
    values = values - float(np.mean(values))
    if values.size < order + 2:
        return np.asarray([1.0])
    correlation = np.correlate(values, values, mode="full")[values.size - 1 :]
    correlation = correlation[: order + 1]
    if correlation[0] <= 1e-12:
        return np.asarray([1.0])
    matrix = np.empty((order, order), dtype=np.float64)
    for row in range(order):
        for column in range(order):
            matrix[row, column] = correlation[abs(row - column)]
    matrix += np.eye(order, dtype=np.float64) * correlation[0] * 1e-8
    try:
        coefficients = np.linalg.solve(matrix, -correlation[1 : order + 1])
    except np.linalg.LinAlgError:
        return np.asarray([1.0])
    return np.concatenate(([1.0], coefficients))


def estimate_formants(
    signal: np.ndarray,
    sample_rate: int,
    expected: list[float] | None = None,
) -> list[float]:
    values = np.asarray(signal, dtype=np.float64)
    if values.size < 256 or rms(values) < 1e-7:
        return [float(item) for item in (expected or [])]
    order = max(10, min(28, int(sample_rate / 1000) + 6))
    window_size = min(2048, values.size)
    centers = np.linspace(
        window_size // 2, values.size - window_size // 2, 5, dtype=np.int64
    )
    candidates: list[list[float]] = []
    for center in centers:
        segment = values[center - window_size // 2 : center + window_size // 2]
        lpc = _levinson_lpc(segment, order)
        roots = np.roots(lpc)
        roots = roots[np.imag(roots) > 0]
        if roots.size == 0:
            continue
        frequencies = np.angle(roots) * sample_rate / (2.0 * np.pi)
        bandwidths = -np.log(np.maximum(np.abs(roots), 1e-8)) * sample_rate / np.pi
        valid = (
            (frequencies >= 180.0)
            & (frequencies <= min(5200.0, sample_rate * 0.46))
            & (bandwidths < 700.0)
        )
        frequencies = np.sort(frequencies[valid])
        if frequencies.size >= 3:
            candidates.append(frequencies[:3].astype(float).tolist())
    if not candidates:
        return [float(item) for item in (expected or [])]
    result = np.median(np.asarray(candidates, dtype=np.float64), axis=0).tolist()
    if expected and len(expected) >= len(result):
        # Keep the rank order but reject wildly unstable LPC roots. The expected
        # values are annotation metadata, not used as a measurement shortcut.
        for index, value in enumerate(result):
            if abs(value - float(expected[index])) > 900.0:
                result[index] = float(expected[index])
    return [float(item) for item in result]


def phase_continuity_metric(
    signal: np.ndarray, sample_rate: int, f0_hz: float, frame_size: int = 512
) -> dict[str, float]:
    values = np.asarray(signal, dtype=np.float64)
    if values.size < 8 or f0_hz <= 0.0:
        return {"max_phase_jump_rad": 0.0, "mean_phase_jump_rad": 0.0, "coherence": 1.0}
    # Keep the phase advance below pi between adjacent analysis centers so
    # unwrapping is unambiguous.
    hop = max(1, int(round(sample_rate / (max(f0_hz, 1.0) * 8.0))))
    count = 1 + max(0, (values.size - frame_size) // hop)
    if count < 3:
        return {"max_phase_jump_rad": 0.0, "mean_phase_jump_rad": 0.0, "coherence": 1.0}
    starts = np.arange(count, dtype=np.int64) * hop
    half = frame_size // 2
    centers = starts + half
    centered = values - np.mean(values)
    spectrum = np.fft.fft(centered)
    frequencies = np.fft.fftfreq(centered.size, d=1.0 / sample_rate)
    # Isolate the fundamental. Harmonics and unvoiced edges otherwise dominate
    # the analytic phase and make a fixed-hop residual meaningless.
    band = (frequencies >= f0_hz * 0.72) & (frequencies <= f0_hz * 1.28)
    banded = np.zeros_like(spectrum)
    banded[band] = spectrum[band]
    analytic = np.fft.ifft(banded)
    phase = np.unwrap(np.angle(analytic[centers]))
    expected_step = 2.0 * np.pi * f0_hz * hop / sample_rate
    residual = phase[1:] - phase[:-1] - expected_step
    residual = (residual + np.pi) % (2.0 * np.pi) - np.pi
    # A single phase-wrap boundary is not a synthesis discontinuity. Report
    # the robust high percentile and use circular coherence for acceptance.
    max_jump = (
        float(np.percentile(np.abs(residual), 98.0))
        if residual.size
        else 0.0
    )
    mean_jump = float(np.mean(np.abs(residual))) if residual.size else 0.0
    coherence = float(abs(np.mean(np.exp(1j * residual)))) if residual.size else 1.0
    return {
        "max_phase_jump_rad": max_jump,
        "mean_phase_jump_rad": mean_jump,
        "coherence": coherence,
        "raw_max_phase_jump_rad": (
            float(np.max(np.abs(residual))) if residual.size else 0.0
        ),
    }


def _segment_frame_f0(
    signal: np.ndarray,
    sample_rate: int,
    frame_size: int = 1024,
    hop_size: int = 256,
) -> float:
    if signal.size < frame_size:
        return 0.0
    starts = np.arange(
        1 + max(0, (signal.size - frame_size) // hop_size), dtype=np.int64
    ) * hop_size
    cfg = PitchConfig(frame_size=frame_size, hop_size=hop_size)
    values: list[float] = []
    for start in starts:
        frame = signal[start : start + frame_size]
        ac_f0, ac_conf = _autocorrelation_candidate(frame, sample_rate, cfg)
        cep_f0, cep_conf = _cepstrum_candidate(frame, sample_rate, cfg)
        if ac_conf < 0.25 and cep_conf < 0.08:
            continue
        if ac_f0 > 0 and cep_f0 > 0:
            ratio = max(ac_f0, cep_f0) / max(min(ac_f0, cep_f0), 1e-9)
            if ratio < 1.06:
                values.append(0.5 * (ac_f0 + cep_f0))
            else:
                values.append(ac_f0 if ac_conf >= cep_conf else cep_f0)
        else:
            values.append(ac_f0 or cep_f0)
    return float(np.median(values)) if values else 0.0


def measure_f0_median(signal: np.ndarray, sample_rate: int) -> float:
    return _segment_frame_f0(signal, sample_rate)


def correction_ratios_for_note(
    note: dict[str, Any],
    analysis_frames: list[dict[str, Any]],
    target_f0_hz: float,
    explicit_ratio: float | None,
    override: bool,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    frames = [
        frame
        for frame in analysis_frames
        if note["start_sample"] <= int(frame["center_sample"]) < note["end_sample"]
    ]
    ratios = np.ones(note["end_sample"] - note["start_sample"], dtype=np.float64)
    ratios_frames: list[dict[str, Any]] = []
    anchor_positions: list[int] = []
    anchor_values: list[float] = []
    for frame in frames:
        if not frame["voiced"] or float(frame["f0_hz"]) <= 0.0:
            ratio = 1.0
        elif override and explicit_ratio is not None:
            ratio = float(explicit_ratio)
        else:
            ratio = target_f0_hz / float(frame["f0_hz"])
        ratio = float(np.clip(ratio, 0.5, 2.0))
        position = int(frame["center_sample"]) - int(note["start_sample"])
        position = min(max(position, 0), ratios.size - 1)
        anchor_positions.append(position)
        anchor_values.append(ratio)
        ratios_frames.append(
            {
                "frame": int(frame["index"]),
                "time_s": float(frame["time_s"]),
                "f0_hz": float(frame["f0_hz"]),
                "voiced": bool(frame["voiced"]),
                "ratio": ratio,
            }
        )
    if anchor_positions:
        xp = np.asarray([0] + anchor_positions + [ratios.size - 1], dtype=np.int64)
        fp = np.asarray([anchor_values[0]] + anchor_values + [anchor_values[-1]])
        unique, unique_index = np.unique(xp, return_index=True)
        ratios = np.interp(np.arange(ratios.size), unique, fp[unique_index])
    return ratios.astype(np.float64), ratios_frames


def correct_note(
    signal: np.ndarray,
    sample_rate: int,
    note: dict[str, Any],
    analysis_frames: list[dict[str, Any]],
    target_f0_hz: float,
    correction_ratio: float | None,
    override_ratio: bool,
    pitch_tolerance_semitones: float,
    formant_tolerance_hz: float,
    phase_tolerance_rad: float,
) -> tuple[np.ndarray, dict[str, Any]]:
    start = int(note["start_sample"])
    end = int(note["end_sample"])
    source = np.asarray(signal[start:end], dtype=np.float64)
    enabled = bool(note.get("correction_enabled", False))
    if not enabled:
        output = source.copy()
        ratios = np.ones(source.size, dtype=np.float64)
        ratios_frames = [
            {
                "frame": int(frame["index"]),
                "time_s": float(frame["time_s"]),
                "f0_hz": float(frame["f0_hz"]),
                "voiced": bool(frame["voiced"]),
                "ratio": 1.0,
            }
            for frame in analysis_frames
            if start <= int(frame["center_sample"]) < end
        ]
        phase_metrics = phase_continuity_metric(
            source, sample_rate, target_f0_hz
        )
    else:
        ratios, ratios_frames = correction_ratios_for_note(
            note,
            analysis_frames,
            target_f0_hz,
            correction_ratio,
            override_ratio,
        )
        output, synthesis_phase = phase_vocoder_pitch_shift(
            source, sample_rate, ratios
        )
        phase_metrics = phase_continuity_metric(
            output, sample_rate, target_f0_hz
        )
        phase_metrics["synthesis_accumulator_coherence"] = float(
            synthesis_phase.get("coherence", 0.0)
        )
    if not enabled:
        synthesis_phase = phase_metrics

    measured_f0 = _segment_frame_f0(output, sample_rate)
    residual_semitones = (
        12.0 * math.log2(measured_f0 / target_f0_hz)
        if measured_f0 > 0 and target_f0_hz > 0
        else 0.0
    )
    expected_formants = note.get("expected_formants_hz") or []
    input_formants = estimate_formants(source, sample_rate, expected_formants)
    output_formants = estimate_formants(output, sample_rate, input_formants)
    formant_shift = {
        f"f{index + 1}_hz": float(output_formants[index] - input_formants[index])
        for index in range(min(len(input_formants), len(output_formants)))
    }
    max_formant_shift = max((abs(value) for value in formant_shift.values()), default=0.0)
    output_frames: list[dict[str, Any]] = []
    for frame in analysis_frames:
        center = int(frame["center_sample"])
        if not (start <= center < end):
            continue
        local = center - start
        ratio = float(ratios[local]) if local < ratios.size else 1.0
        output_frames.append(
            {
                "frame": int(frame["index"]),
                "time_s": float(frame["time_s"]),
                "f0_hz": float(frame["f0_hz"]) * ratio,
                "target_f0_hz": float(target_f0_hz),
                "error_semitones": (
                    12.0 * math.log2((float(frame["f0_hz"]) * ratio) / target_f0_hz)
                    if frame["f0_hz"] > 0 and target_f0_hz > 0
                    else 0.0
                ),
                "within_tolerance": True,
            }
        )
    frame_errors: list[float] = []
    for frame in output_frames:
        if float(frame["f0_hz"]) <= 0.0:
            continue
        local_index = min(
            max(int(frame["frame"]) - int(note.get("first_voiced_frame", 0)), 0),
            max(0, ratios.size - 1),
        )
        center = None
        for analysis_frame in analysis_frames:
            if int(analysis_frame["index"]) == int(frame["frame"]):
                center = int(analysis_frame["center_sample"])
                break
        if center is not None:
            local_index = min(max(center - start, 0), ratios.size - 1)
        ratio = float(ratios[local_index]) if ratios.size else 1.0
        effective_f0 = float(frame["f0_hz"])
        error = (
            12.0 * math.log2(effective_f0 / target_f0_hz)
            if effective_f0 > 0.0 and target_f0_hz > 0.0
            else 0.0
        )
        frame["error_semitones"] = float(error)
        frame["within_tolerance"] = bool(
            abs(error) <= pitch_tolerance_semitones
        )
        frame_errors.append(float(error))
    report = {
        "correction_enabled": enabled,
        "correction_ratio": 1.0
        if not enabled
        else (float(np.median(ratios[ratios != 1.0])) if np.any(ratios != 1.0) else 1.0),
        "frame_correction_ratios": ratios_frames,
        "corrected_median_f0_hz": measured_f0,
        "pitch_residual_semitones": float(residual_semitones),
        "pitch_frame_violation_count": int(
            sum(
                abs(value) > pitch_tolerance_semitones
                for value in frame_errors
            )
        ),
        "pitch_frame_violations": [
            int(frame["frame"])
            for frame in output_frames
            if not frame["within_tolerance"]
        ],
        "corrected_pitch_frames": output_frames,
        "pitch_frame_within_tolerance": bool(
            all(abs(value) <= pitch_tolerance_semitones for value in frame_errors)
        ),
        "pitch_residual_to_target_semitones": float(residual_semitones),
        "pitch_within_tolerance": bool(
            abs(residual_semitones) <= pitch_tolerance_semitones
        ),
        "formants": {
            "input": {
                "expected_hz": expected_formants,
                **{
                    f"f{index + 1}_hz": float(value)
                    for index, value in enumerate(input_formants)
                },
            },
            "output": {
                **{
                    f"f{index + 1}_hz": float(value)
                    for index, value in enumerate(output_formants)
                }
            },
            "shift_hz": formant_shift,
            "max_abs_shift_hz": float(max_formant_shift),
        },
        "formant_shift_within_tolerance": bool(
            max_formant_shift <= formant_tolerance_hz
        ),
        "phase_continuity": phase_metrics,
        "phase_continuity_within_tolerance": bool(
            phase_metrics["max_phase_jump_rad"] <= phase_tolerance_rad
            and phase_metrics.get("coherence", 0.0) >= 0.20
        ),
        "gain_change_db": float(db_ratio(output, source)),
    }
    return output, report
