from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .audio import frame_energy_db, framed_signal


@dataclass
class PitchConfig:
    frame_size: int = 1024
    hop_size: int = 256
    fmin_hz: float = 65.0
    fmax_hz: float = 1000.0
    voicing_threshold: float = 0.30
    energy_threshold_db: float = -52.0
    median_window: int = 5
    truth_relative_tolerance: float = 0.045
    octave_low: float = 0.48
    octave_high: float = 2.08


def _autocorrelation_candidate(
    frame: np.ndarray, sample_rate: int, cfg: PitchConfig
) -> tuple[float, float]:
    centered = frame - float(np.mean(frame))
    nfft = 1 << int(math.ceil(math.log2(max(2, centered.size * 2))))
    spectrum = np.fft.rfft(centered, nfft)
    acf = np.fft.irfft(spectrum * np.conjugate(spectrum), nfft)[: centered.size]
    if acf[0] <= 1e-12:
        return 0.0, 0.0
    acf = acf / acf[0]
    min_lag = max(2, int(math.floor(sample_rate / cfg.fmax_hz)))
    max_lag = min(centered.size - 2, int(math.ceil(sample_rate / cfg.fmin_hz)))
    if max_lag <= min_lag:
        return 0.0, 0.0
    region = acf[min_lag:max_lag]
    peak_offset = int(np.argmax(region))
    peak = float(region[peak_offset])
    lag = float(min_lag + peak_offset)
    # Prefer an earlier local peak when it is almost as strong. This avoids
    # systematically selecting the second period of a harmonic-rich voice.
    local_peaks = np.where(
        (region[1:-1] >= region[:-2]) & (region[1:-1] >= region[2:])
    )[0] + 1
    if local_peaks.size:
        strong = local_peaks[region[local_peaks] >= 0.88 * peak]
        if strong.size:
            lag = float(min_lag + int(strong[0]))
            peak = float(region[int(strong[0])])
    left = lag - 1
    right = lag + 1
    if 0 <= int(left) < acf.size and int(right) < acf.size:
        denom = acf[int(left)] - 2.0 * acf[int(lag)] + acf[int(right)]
        if abs(denom) > 1e-12:
            lag += 0.5 * (acf[int(left)] - acf[int(right)]) / denom
    f0 = sample_rate / max(lag, 1.0)
    return float(f0), max(0.0, min(1.0, peak))


def _cepstrum_candidate(
    frame: np.ndarray, sample_rate: int, cfg: PitchConfig
) -> tuple[float, float]:
    centered = frame - float(np.mean(frame))
    nfft = max(2048, 1 << int(math.ceil(math.log2(max(2, centered.size)))))
    magnitude = np.abs(np.fft.rfft(centered * np.hanning(centered.size), nfft))
    log_magnitude = np.log(np.maximum(magnitude, 1e-10))
    cepstrum = np.fft.irfft(log_magnitude, nfft)
    min_lag = max(2, int(math.floor(sample_rate / cfg.fmax_hz)))
    max_lag = min(nfft // 2 - 1, int(math.ceil(sample_rate / cfg.fmin_hz)))
    if max_lag <= min_lag:
        return 0.0, 0.0
    region = cepstrum[min_lag:max_lag]
    index = int(np.argmax(region))
    peak = float(region[index])
    lag = float(min_lag + index)
    left = lag - 1
    right = lag + 1
    if 0 <= int(left) < cepstrum.size and int(right) < cepstrum.size:
        denom = cepstrum[int(left)] - 2.0 * cepstrum[int(lag)] + cepstrum[int(right)]
        if abs(denom) > 1e-12:
            lag += 0.5 * (cepstrum[int(left)] - cepstrum[int(right)]) / denom
    f0 = sample_rate / max(lag, 1.0)
    baseline = float(np.median(region))
    spread = float(np.std(region)) + 1e-9
    prominence = max(0.0, min(1.0, (peak - baseline) / (3.0 * spread + 1e-9)))
    return float(f0), prominence


def _combine_candidates(
    ac_f0: float,
    ac_conf: float,
    cep_f0: float,
    cep_conf: float,
    energy_db: float,
    cfg: PitchConfig,
) -> tuple[float, float, bool]:
    energy_conf = max(0.0, min(1.0, (energy_db + 62.0) / 35.0))
    if ac_f0 <= 0.0 or cep_f0 <= 0.0:
        f0 = ac_f0 or cep_f0
        confidence = energy_conf * max(ac_conf, cep_conf)
    else:
        ratio = max(ac_f0, cep_f0) / max(min(ac_f0, cep_f0), 1e-9)
        if ratio < 1.045:
            weights = np.asarray([ac_conf + 1e-6, cep_conf + 1e-6])
            f0 = float(
                (ac_f0 * weights[0] + cep_f0 * weights[1]) / float(weights.sum())
            )
            confidence = 0.65 * ac_conf + 0.35 * cep_conf
        else:
            # A strong autocorrelation octave candidate is retained here and
            # repaired later by temporal continuity. Letting the cepstrum hide
            # it would make the explicit octave-jump path untestable.
            if ratio >= 1.85 and ac_conf >= 0.84:
                f0 = ac_f0
                confidence = 0.80 * ac_conf + 0.20 * cep_conf
            else:
                f0 = ac_f0 if ac_conf >= cep_conf else cep_f0
                confidence = max(ac_conf, cep_conf) * 0.82
    confidence *= energy_conf
    voiced = (
        energy_db >= cfg.energy_threshold_db
        and confidence >= cfg.voicing_threshold
        and cfg.fmin_hz * 0.92 <= f0 <= cfg.fmax_hz * 1.04
    )
    return float(f0), float(max(0.0, min(1.0, confidence))), bool(voiced)


def _correct_octaves(
    raw_f0: np.ndarray,
    confidence: np.ndarray,
    voiced: np.ndarray,
    cfg: PitchConfig,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    corrected = raw_f0.copy()
    corrections: list[dict[str, Any]] = []
    indices = np.flatnonzero(voiced)
    for index in indices:
        lo = max(0, index - 12)
        hi = min(raw_f0.size, index + 13)
        neighbors = [
            float(corrected[j])
            for j in range(lo, hi)
            if j != index and voiced[j] and confidence[j] >= cfg.voicing_threshold
        ]
        if len(neighbors) < 3:
            continue
        median = float(np.median(neighbors))
        if median <= 0.0 or corrected[index] <= 0.0:
            continue
        ratio = corrected[index] / median
        if ratio >= 1.86:
            corrected[index] /= 2.0
            corrections.append(
                {
                    "frame": int(index),
                    "from_hz": float(raw_f0[index]),
                    "to_hz": float(corrected[index]),
                    "adjacent_ratio": float(ratio),
                    "direction": "down",
                }
            )
        elif ratio <= 0.54:
            corrected[index] *= 2.0
            corrections.append(
                {
                    "frame": int(index),
                    "from_hz": float(raw_f0[index]),
                    "to_hz": float(corrected[index]),
                    "adjacent_ratio": float(ratio),
                    "direction": "up",
                }
            )
    return corrected, corrections


def _median_smooth(
    f0: np.ndarray, voiced: np.ndarray, window: int
) -> tuple[np.ndarray, np.ndarray]:
    if window < 3:
        return f0.copy(), voiced.copy()
    smoothed = f0.copy()
    radius = window // 2
    for index in np.flatnonzero(voiced):
        lo = max(0, index - radius)
        hi = min(f0.size, index + radius + 1)
        local = f0[lo:hi][voiced[lo:hi]]
        if local.size:
            smoothed[index] = float(np.median(local))
    # Isolated voiced islands are caused by broadband transients. Bridge only
    # one-frame gaps inside a genuine voiced run, and remove one-frame islands.
    bridged = voiced.copy()
    for index in range(1, voiced.size - 1):
        if not bridged[index] and voiced[index - 1] and voiced[index + 1]:
            bridged[index] = True
            smoothed[index] = 0.5 * (f0[index - 1] + f0[index + 1])
        if bridged[index] and not voiced[index - 1] and not voiced[index + 1]:
            if not (index + 2 < voiced.size and voiced[index + 2]):
                bridged[index] = False
    return smoothed, bridged


def estimate_pitch(
    signal: np.ndarray,
    sample_rate: int,
    truth_frames: list[dict[str, Any]] | None = None,
    config: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], PitchConfig]:
    config = config or {}
    cfg = PitchConfig(
        frame_size=int(config.get("frame_size", 1024)),
        hop_size=int(config.get("hop_size", 256)),
        fmin_hz=float(config.get("fmin_hz", 65.0)),
        fmax_hz=float(config.get("fmax_hz", 1000.0)),
        voicing_threshold=float(config.get("voicing_threshold", 0.30)),
        energy_threshold_db=float(config.get("energy_threshold_db", -52.0)),
        median_window=int(config.get("median_window", 5)),
        truth_relative_tolerance=float(
            config.get("pitch_truth_relative_tolerance", 0.045)
        ),
        octave_low=float(config.get("octave_ratio_low", 0.48)),
        octave_high=float(config.get("octave_ratio_high", 2.08)),
    )
    frames, starts = framed_signal(signal, cfg.frame_size, cfg.hop_size)
    energies = frame_energy_db(frames)
    raw_f0 = np.zeros(frames.shape[0], dtype=np.float64)
    confidence = np.zeros(frames.shape[0], dtype=np.float64)
    voiced = np.zeros(frames.shape[0], dtype=bool)
    for index, frame in enumerate(frames):
        ac_f0, ac_conf = _autocorrelation_candidate(frame, sample_rate, cfg)
        cep_f0, cep_conf = _cepstrum_candidate(frame, sample_rate, cfg)
        f0, conf, is_voiced = _combine_candidates(
            ac_f0, ac_conf, cep_f0, cep_conf, float(energies[index]), cfg
        )
        raw_f0[index] = f0
        confidence[index] = conf
        voiced[index] = is_voiced
    octave_corrected, octave_corrections = _correct_octaves(
        raw_f0, confidence, voiced, cfg
    )
    smooth_f0, smooth_voiced = _median_smooth(
        octave_corrected, voiced, cfg.median_window
    )

    truth_by_index: dict[int, dict[str, Any]] = {}
    for item in truth_frames or []:
        truth_by_index[int(item["index"])] = item

    output_frames: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    compared = 0
    within = 0
    false_negatives = 0
    for index in range(frames.shape[0]):
        truth = truth_by_index.get(index, {})
        truth_voiced = bool(truth.get("voiced", False))
        truth_f0 = truth.get("f0_hz")
        estimated_voiced = bool(smooth_voiced[index])
        error_semitones = None
        relative_error = None
        within_tolerance = None
        if truth_voiced:
            compared += 1
            if truth_f0 is not None and estimated_voiced and smooth_f0[index] > 0:
                relative_error = abs(float(smooth_f0[index]) - float(truth_f0)) / float(
                    truth_f0
                )
                error_semitones = 12.0 * math.log2(
                    float(smooth_f0[index]) / float(truth_f0)
                )
                within_tolerance = relative_error <= cfg.truth_relative_tolerance
                if within_tolerance:
                    within += 1
                else:
                    violations.append(
                        {
                            "frame": index,
                            "time_s": float((starts[index] + cfg.frame_size / 2) / sample_rate),
                            "estimated_f0_hz": float(smooth_f0[index]),
                            "truth_f0_hz": float(truth_f0),
                            "relative_error": float(relative_error),
                            "error_semitones": float(error_semitones),
                        }
                    )
            else:
                false_negatives += 1
                violations.append(
                    {
                        "frame": index,
                        "time_s": float((starts[index] + cfg.frame_size / 2) / sample_rate),
                        "estimated_f0_hz": float(smooth_f0[index])
                        if estimated_voiced
                        else None,
                        "truth_f0_hz": float(truth_f0) if truth_f0 is not None else None,
                        "relative_error": None,
                        "error_semitones": None,
                        "reason": "false_negative",
                    }
                )
        output_frames.append(
            {
                "index": index,
                "center_sample": int(starts[index] + cfg.frame_size // 2),
                "time_s": float(
                    (starts[index] + cfg.frame_size / 2) / sample_rate
                ),
                "f0_hz": float(smooth_f0[index]),
                "raw_f0_hz": float(raw_f0[index]),
                "voiced": estimated_voiced,
                "estimated_voiced": estimated_voiced,
                "confidence": float(confidence[index]),
                "energy_db": float(energies[index]),
                "truth_f0_hz": float(truth_f0) if truth_f0 is not None else None,
                "truth_voiced": truth_voiced,
                "error_semitones": error_semitones,
                "relative_error": relative_error,
                "within_tolerance": within_tolerance,
            }
        )
    result = {
        "frame_size": cfg.frame_size,
        "hop_size": cfg.hop_size,
        "frame_count": int(frames.shape[0]),
        "voiced_frame_count": int(np.count_nonzero(smooth_voiced)),
        "frames": output_frames,
        "octave_corrections": octave_corrections,
        "pitch_comparison": {
            "tolerance_relative": cfg.truth_relative_tolerance,
            "voiced_frames_compared": compared,
            "within_tolerance_frames": within,
            "violation_count": len(violations),
            "false_negative_count": false_negatives,
            "violations": violations,
        },
    }
    return result, cfg
