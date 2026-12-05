"""Per-shot periodic flicker estimation and frequency-domain notch repair."""

from __future__ import annotations

from typing import Any

import numpy as np


def _fill_flagged(values: np.ndarray, flagged: np.ndarray) -> np.ndarray:
    """Linearly interpolate flagged samples; keep a copy of the input."""

    y = np.asarray(values, dtype=np.float64).copy()
    mask = np.asarray(flagged, dtype=bool)
    if not mask.any():
        return y
    good = np.flatnonzero(~mask)
    if good.size == 0:
        raise ValueError("all frames are flagged as damaged")
    bad = np.flatnonzero(mask)
    y[bad] = np.interp(bad, good, y[good])
    return y


def remove_polynomial_trend(values: np.ndarray, degree: int = 2) -> tuple[np.ndarray, np.ndarray]:
    x = np.arange(values.size, dtype=np.float64)
    x -= x.mean()
    scale = max(float(np.max(np.abs(x))), 1.0)
    x /= scale
    design = np.vstack([x**power for power in range(degree + 1)]).T
    coeff, *_ = np.linalg.lstsq(design, np.asarray(values, dtype=np.float64), rcond=None)
    baseline = design @ coeff
    return np.asarray(values, dtype=np.float64) - baseline, baseline


def _fit_sinusoid(
    values: np.ndarray,
    frequency_cycles_per_frame: float,
    start_frame: int = 0,
) -> dict[str, float]:
    n = np.arange(values.size, dtype=np.float64) + float(start_frame)
    phase = 2.0 * np.pi * float(frequency_cycles_per_frame) * n
    design = np.column_stack((np.sin(phase), np.cos(phase)))
    coeff, *_ = np.linalg.lstsq(design, np.asarray(values, dtype=np.float64), rcond=None)
    amp = float(np.hypot(coeff[0], coeff[1]))
    phase_rad = float(np.arctan2(coeff[1], coeff[0]))
    fitted = design @ coeff
    residual = np.asarray(values, dtype=np.float64) - fitted
    total_var = float(np.sum((np.asarray(values, dtype=np.float64) - np.mean(values)) ** 2))
    residual_var = float(np.sum(residual**2))
    explained = 0.0 if total_var <= 1e-15 else max(0.0, min(1.0, 1.0 - residual_var / total_var))
    return {
        "amplitude": amp,
        "phase_rad": phase_rad,
        "fit_rms": float(np.sqrt(np.mean(fitted**2))),
        "residual_rms": float(np.sqrt(np.mean(residual**2))),
        "explained_variance": float(explained),
    }


def estimate_flicker(
    brightness: np.ndarray,
    damage_flags: np.ndarray,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Estimate dominant periodic flicker from one shot.

    The estimator interpolates damaged frames, removes a low-order exposure
    trend, finds the dominant FFT peak in the permitted period range, and
    refines period/amplitude with a least-squares sinusoid projection.
    """

    y = _fill_flagged(brightness, damage_flags)
    detrended, baseline = remove_polynomial_trend(y, degree=2)
    n = int(y.size)
    if n < 8:
        raise ValueError("shot is too short for flicker estimation")

    min_period = 2.0
    max_period = max(3.0, min(float(n) / 2.5, 48.0))
    spectrum = np.fft.rfft(detrended)
    power = np.abs(spectrum) ** 2
    freqs = np.fft.rfftfreq(n, d=1.0)

    valid = (freqs >= 1.0 / max_period) & (freqs <= 1.0 / min_period)
    valid &= freqs > 0
    indices = np.flatnonzero(valid)
    if indices.size == 0:
        raise ValueError("no valid FFT bins in flicker period range")

    peak_bin = int(indices[np.argmax(power[indices])])
    mag = np.abs(spectrum)
    delta = 0.0
    if 0 < peak_bin < mag.size - 1:
        left, center, right = np.log(max(mag[peak_bin - 1], 1e-15)), np.log(max(mag[peak_bin], 1e-15)), np.log(max(mag[peak_bin + 1], 1e-15))
        denom = left - 2.0 * center + right
        if abs(denom) > 1e-15:
            delta = float(np.clip(0.5 * (left - right) / denom, -0.5, 0.5))
    initial_freq = max(1e-9, (float(peak_bin) + delta) / float(n))

    # Refine on a local frequency grid. This removes FFT-bin quantisation for
    # non-integer periods while remaining deterministic and dependency-free.
    half_span = 0.55 / float(n)
    grid = np.linspace(initial_freq - half_span, initial_freq + half_span, 441)
    best_freq = initial_freq
    best_power = -1.0
    for freq in grid:
        if freq <= 0.0:
            continue
        phase = 2.0 * np.pi * freq * np.arange(n, dtype=np.float64)
        design = np.column_stack((np.sin(phase), np.cos(phase)))
        coeff, *_ = np.linalg.lstsq(design, detrended, rcond=None)
        candidate_power = float(coeff[0] ** 2 + coeff[1] ** 2)
        if candidate_power > best_power:
            best_power = candidate_power
            best_freq = float(freq)

    # One quadratic pass around the best grid point.
    step = grid[1] - grid[0]
    candidates = np.array([best_freq - step, best_freq, best_freq + step], dtype=np.float64)
    powers = []
    for freq in candidates:
        phase = 2.0 * np.pi * freq * np.arange(n, dtype=np.float64)
        design = np.column_stack((np.sin(phase), np.cos(phase)))
        coeff, *_ = np.linalg.lstsq(design, detrended, rcond=None)
        powers.append(float(coeff[0] ** 2 + coeff[1] ** 2))
    if powers[0] >= powers[1] and powers[0] >= powers[2]:
        best_freq = float(candidates[0])
    elif powers[2] >= powers[1]:
        best_freq = float(candidates[2])

    period = 1.0 / best_freq
    fit = _fit_sinusoid(detrended, best_freq)

    peak_power = float(power[peak_bin])
    neighborhood = np.zeros(power.size, dtype=bool)
    lo = max(0, peak_bin - 2)
    hi = min(power.size, peak_bin + 3)
    neighborhood[lo:hi] = True
    valid_background = indices[~neighborhood[indices]]
    if valid_background.size:
        background_power = float(np.median(power[valid_background]))
    else:
        background_power = 1e-15
    frequency_confidence = float(
        np.clip(1.0 - background_power / max(peak_power, 1e-15), 0.0, 1.0)
    )
    snr_db = float(10.0 * np.log10(max(peak_power, 1e-15) / max(background_power, 1e-15)))

    return {
        "period_frames": float(period),
        "amplitude": float(fit["amplitude"]),
        "phase_rad": float(fit["phase_rad"]),
        "frequency_cycles_per_frame": float(best_freq),
        "fft_peak_bin": peak_bin,
        "fft_peak_hz_equiv": float(best_freq * config["fps"]),
        "frequency_confidence": frequency_confidence,
        "spectral_snr_db": snr_db,
        "explained_variance": float(fit["explained_variance"]),
        "fit_residual_rms": float(fit["residual_rms"]),
        "baseline": baseline,
        "detrended": detrended,
        "interpolated_frames": int(np.sum(damage_flags)),
    }


def apply_notch_filter(
    brightness: np.ndarray,
    damage_flags: np.ndarray,
    period_frames: float,
    config: dict[str, Any],
) -> tuple[np.ndarray, dict[str, Any]]:
    """Apply a symmetric zero-phase FFT band-stop at the flicker frequency."""

    y = _fill_flagged(brightness, damage_flags)
    detrended, baseline = remove_polynomial_trend(y, degree=2)
    n = int(y.size)
    nfft = n
    spectrum = np.fft.rfft(detrended, n=nfft)
    width = max(1, int(config["processing"].get("notch_width_bins", 1)))
    harmonics = max(1, int(config["processing"].get("notch_harmonics", 1)))
    masked_bins: list[int] = []
    safe_period = max(float(period_frames), 1.0)
    for harmonic in range(1, harmonics + 1):
        target = int(round(float(harmonic) * n / safe_period))
        if target < 2:
            continue
        for offset in range(-width, width + 1):
            left_index = target + offset
            right_index = n - left_index
            if 0 <= left_index < spectrum.size:
                spectrum[left_index] = 0.0
                masked_bins.append(left_index)
            if 0 <= right_index < spectrum.size:
                spectrum[right_index] = 0.0
                masked_bins.append(right_index)
    masked_bins = sorted(set(masked_bins))
    notched = np.fft.irfft(spectrum, n=nfft)
    corrected = baseline + notched

    # A very narrow notch can leave sub-bin leakage on unusual period steps.
    # Refine only when the residual is still material; the correction remains
    # a frequency-selective subtraction of the estimated flicker component.
    freq = 1.0 / safe_period
    residual_fit = _fit_sinusoid(remove_polynomial_trend(corrected, degree=2)[0], freq)
    refinement_applied = False
    refined_residual_amplitude = float(residual_fit["amplitude"])
    if refined_residual_amplitude > 0.25:
        component_fit = _fit_sinusoid(detrended, freq)
        phase = 2.0 * np.pi * freq * np.arange(n, dtype=np.float64)
        t = np.column_stack((np.sin(phase), np.cos(phase)))
        coeff, *_ = np.linalg.lstsq(t, detrended, rcond=None)
        corrective = t @ coeff
        corrected = corrected - corrective
        refinement_applied = True
        refined_residual_amplitude = float(
            _fit_sinusoid(remove_polynomial_trend(corrected, degree=2)[0], freq)["amplitude"]
        )

    correction_amount = y - corrected
    return corrected, {
        "method": "zero_phase_fft_bandstop",
        "masked_fft_bins": masked_bins,
        "notch_width_bins": width,
        "harmonics": harmonics,
        "residual_amplitude_after": refined_residual_amplitude,
        "least_squares_refinement_applied": refinement_applied,
        "correction_rms": float(np.sqrt(np.mean(correction_amount**2))),
    }


def shot_residual_table(
    shot_id: str,
    start_frame: int,
    original: np.ndarray,
    corrected: np.ndarray,
    estimate: dict[str, Any],
    damage_flags: np.ndarray,
    field_parity: np.ndarray | None = None,
) -> list[dict[str, Any]]:
    """Create per-frame before/after residual and correction values."""

    baseline = estimate["baseline"]
    before = np.asarray(original, dtype=np.float64) - baseline
    after = np.asarray(corrected, dtype=np.float64) - baseline
    correction = np.asarray(original, dtype=np.float64) - np.asarray(corrected, dtype=np.float64)
    rows: list[dict[str, Any]] = []
    for index in range(original.size):
        rows.append(
            {
                "frame": int(start_frame + index),
                "shot_id": shot_id,
                "original_brightness": float(original[index]),
                "corrected_brightness": float(corrected[index]),
                "correction_amount": float(correction[index]),
                "residual_before": float(before[index]),
                "residual_after": float(after[index]),
                "field_parity": (
                    int(field_parity[index]) if field_parity is not None else None
                ),
                "damage_flagged": bool(damage_flags[index]),
            }
        )
    return rows


def deviation_sources(
    estimate: dict[str, Any],
    frames: int,
    period_truth: float,
    damage_ratio: float,
    period_ok: bool,
    amplitude_ok: bool,
) -> list[str]:
    sources: list[str] = []
    if estimate["frequency_confidence"] < 0.55:
        sources.append("频域置信度不足：闪烁峰与背景谱的分离度低")
    if frames < 3.0 * max(float(period_truth), 1.0):
        sources.append("观测窗口不足三个闪烁周期，周期分辨率受限")
    if damage_ratio > 0.10:
        sources.append("损伤帧比例过高，插值处理可能改变正弦相位/幅值")
    if (not period_ok) and estimate["frequency_confidence"] >= 0.55:
        sources.append("周期估计偏离：频谱泄漏、非整周期或基线漂移与闪烁峰混叠")
    if (not amplitude_ok) and estimate["frequency_confidence"] >= 0.55:
        sources.append("幅值估计偏离：损伤异常或曝光均值变化进入正弦最小二乘拟合")
    return sources

