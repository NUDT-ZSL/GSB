"""Constrained per-segment gain solving, avoidance, smoothing, and chapter render."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .constants import (
    ACCOMPANIMENT_METRIC,
    DEFAULT_CAP_TOLERANCE_DB,
    DEFAULT_FRAME_SIZE,
    DEFAULT_HOP_SIZE,
    DEFAULT_LOUDNESS_TOLERANCE_DB,
    DEFAULT_MAX_GAIN_SLOPE_DB_PER_S,
    DEFAULT_RAMP_SECONDS,
    DEFAULT_SAFETY_MARGIN_DB,
    DEFAULT_SEGMENT_SECONDS,
    DEFAULT_SPEECH_BAND_HZ,
    LOUDNESS_METRIC,
    amp_from_db,
    db_from_amplitude,
)
from .gating import build_gates
from .masking import (
    estimate_masking,
    masking_snr_db,
    speech_band_bins,
    stft,
    istft,
)
from .project import load_array


def active_sample_mask(chapter: dict[str, Any]) -> np.ndarray:
    length = int(chapter["duration_samples"])
    mask = np.zeros(length, dtype=bool)
    for phoneme in chapter.get("phonemes", []):
        if phoneme.get("kind") in {"voiced", "unvoiced"}:
            start = max(0, int(phoneme["start_sample"]))
            end = min(length, int(phoneme["end_sample"]))
            if end > start:
                mask[start:end] = True
    return mask


def rms_dbfs(signal: np.ndarray, mask: np.ndarray | None = None) -> float:
    values = np.asarray(signal, dtype=np.float64)
    if mask is not None:
        values = values[np.asarray(mask, dtype=bool)]
    if values.size == 0:
        return -120.0
    return float(db_from_amplitude(np.sqrt(np.mean(values**2))))


def peak_dbfs(signal: np.ndarray) -> float:
    values = np.asarray(signal, dtype=np.float64)
    if values.size == 0:
        return -120.0
    return float(db_from_amplitude(np.max(np.abs(values))))


def _segment_bounds(length: int, segment_samples: int) -> list[tuple[int, int]]:
    return [
        (start, min(length, start + segment_samples))
        for start in range(0, max(1, length), segment_samples)
    ]


def _smoothstep(values: np.ndarray) -> np.ndarray:
    return values * values * (3.0 - 2.0 * values)


def smooth_segment_curve(
    segment_gains_db: np.ndarray,
    segment_bounds: list[tuple[int, int]],
    length: int,
    sample_rate: int,
    *,
    ramp_s: float = DEFAULT_RAMP_SECONDS,
    max_slope_db_per_s: float = DEFAULT_MAX_GAIN_SLOPE_DB_PER_S,
) -> tuple[np.ndarray, np.ndarray]:
    """Upsample segment gains and smooth every segment boundary.

    The transition length is derived from the gain change and the configured
    slope ceiling, so the smoothed curve cannot introduce a fast audible step.
    """

    raw = np.zeros(int(length), dtype=np.float64)
    for gain, (start, end) in zip(segment_gains_db, segment_bounds):
        raw[start:end] = float(gain)
    smoothed = raw.copy()
    for index in range(1, len(segment_bounds)):
        boundary = int(segment_bounds[index][0])
        previous_gain = float(segment_gains_db[index - 1])
        next_gain = float(segment_gains_db[index])
        delta = next_gain - previous_gain
        if abs(delta) < 1e-9:
            continue
        previous_length = segment_bounds[index - 1][1] - segment_bounds[index - 1][0]
        next_length = segment_bounds[index][1] - segment_bounds[index][0]
        minimum_ramp = max(1, int(round(float(ramp_s) * sample_rate)))
        slope_ramp = int(
            np.ceil(1.5 * abs(delta) * sample_rate / max(1e-6, max_slope_db_per_s))
        )
        ramp_length = max(minimum_ramp, slope_ramp)
        ramp_length = min(ramp_length, previous_length, next_length)
        start = max(segment_bounds[index - 1][0], boundary - ramp_length // 2)
        end = min(segment_bounds[index][1], start + ramp_length)
        if end <= start:
            continue
        phase = np.linspace(0.0, 1.0, end - start, endpoint=True)
        smoothed[start:end] = previous_gain + delta * _smoothstep(phase)

    # Numerical hard ceiling: no sample-to-sample gain change may exceed the limit.
    max_step = float(max_slope_db_per_s) / float(sample_rate)
    for index in range(1, smoothed.size):
        change = smoothed[index] - smoothed[index - 1]
        if change > max_step:
            smoothed[index] = smoothed[index - 1] + max_step
        elif change < -max_step:
            smoothed[index] = smoothed[index - 1] - max_step
    return raw, smoothed


def apply_frequency_avoidance(
    accompaniment: np.ndarray,
    masked_frames: np.ndarray,
    bins: np.ndarray,
    *,
    depth_db: float,
    frame_size: int = DEFAULT_FRAME_SIZE,
    hop_size: int = DEFAULT_HOP_SIZE,
) -> np.ndarray:
    if depth_db <= 0.0 or not np.any(masked_frames):
        return np.asarray(accompaniment, dtype=np.float64).copy()
    spectrum, _ = stft(
        accompaniment, frame_size=frame_size, hop_size=hop_size
    )
    count = min(spectrum.shape[0], np.asarray(masked_frames).size)
    if count == 0:
        return np.asarray(accompaniment, dtype=np.float64).copy()
    gain = 10.0 ** (-float(depth_db) / 20.0)
    rows = np.flatnonzero(np.asarray(masked_frames, dtype=bool)[:count])
    if rows.size:
        spectrum[np.ix_(rows, bins)] *= gain
    return istft(
        spectrum,
        frame_size=frame_size,
        hop_size=hop_size,
        length=int(accompaniment.size),
    )


def _mask_stats_for_segment(
    masking: dict[str, Any],
    gates: dict[str, Any],
    start: int,
    end: int,
) -> tuple[float, float]:
    frame_starts = np.asarray(masking["frame_starts"])
    centers = frame_starts + int(masking["frame_size"]) // 2
    in_segment = (centers >= start) & (centers < end)
    active = np.asarray(gates["speech_active"], dtype=bool) & in_segment
    masked = np.asarray(masking["masked"], dtype=bool) & in_segment
    if not np.any(masked):
        return 0.0, 0.0
    excess = np.asarray(masking["masking_excess_db"], dtype=np.float64)
    mean_masked_excess = float(np.mean(excess[masked]))
    fraction = float(np.count_nonzero(masked) / max(1, np.count_nonzero(active)))
    return mean_masked_excess, fraction


def solve_gains(
    chapter: dict[str, Any],
    dialogue: np.ndarray,
    accompaniment: np.ndarray,
    gates: dict[str, Any],
    masking: dict[str, Any],
    *,
    segment_seconds: float = DEFAULT_SEGMENT_SECONDS,
    safety_margin_db: float = DEFAULT_SAFETY_MARGIN_DB,
    ramp_s: float = DEFAULT_RAMP_SECONDS,
    max_slope_db_per_s: float = DEFAULT_MAX_GAIN_SLOPE_DB_PER_S,
) -> dict[str, Any]:
    """Solve dialogue and accompaniment gains under loudness and cap constraints."""

    sample_rate = int(chapter["sample_rate"])
    length = int(chapter["duration_samples"])
    segment_samples = max(1, int(round(float(segment_seconds) * sample_rate)))
    bounds = _segment_bounds(length, segment_samples)
    active_samples = active_sample_mask(chapter)
    current_dialogue_db = rms_dbfs(dialogue, active_samples)
    target_dbfs = float(chapter["target_dialogue_dbfs"])
    global_dialogue_gain_db = target_dbfs - current_dialogue_db
    # A conservative peak guard keeps gain legal without silently re-normalizing.
    post_peak = peak_dbfs(dialogue) + global_dialogue_gain_db
    if post_peak > -0.1:
        global_dialogue_gain_db -= post_peak + 0.1

    dialogue_segment_gains = np.zeros(len(bounds), dtype=np.float64)
    for number, (start, end) in enumerate(bounds):
        segment_active = active_samples[start:end]
        if np.any(segment_active):
            local_gain_db = target_dbfs - rms_dbfs(
                dialogue[start:end], segment_active
            )
        else:
            local_gain_db = global_dialogue_gain_db
        local_gain_db = min(
            local_gain_db, -0.1 - peak_dbfs(dialogue[start:end])
        )
        dialogue_segment_gains[number] = float(
            max(
                global_dialogue_gain_db - 6.0,
                min(global_dialogue_gain_db + 6.0, local_gain_db),
            )
        )

    dialogue_raw_curve, dialogue_curve = smooth_segment_curve(
        dialogue_segment_gains,
        bounds,
        length,
        sample_rate,
        ramp_s=ramp_s,
        max_slope_db_per_s=max_slope_db_per_s,
    )
    for _ in range(3):
        measured_db = rms_dbfs(dialogue * amp_from_db(dialogue_curve), active_samples)
        correction_db = target_dbfs - measured_db
        if abs(correction_db) <= 0.005:
            break
        dialogue_segment_gains = dialogue_segment_gains + correction_db
        dialogue_raw_curve, dialogue_curve = smooth_segment_curve(
            dialogue_segment_gains,
            bounds,
            length,
            sample_rate,
            ramp_s=ramp_s,
            max_slope_db_per_s=max_slope_db_per_s,
        )
    dialogue_gain_db = float(np.mean(dialogue_segment_gains))

    branch = str(masking["branch"])
    cap_dbfs = float(chapter["accompaniment_max_dbfs"])
    segments: list[dict[str, Any]] = []
    accompaniment_gains: list[float] = []
    for segment_number, (start, end) in enumerate(bounds):
        raw_music_db = rms_dbfs(accompaniment[start:end])
        segment_active = active_samples[start:end]
        raw_speech_db = rms_dbfs(dialogue[start:end], segment_active)
        segment_dialogue_gain_db = float(dialogue_segment_gains[segment_number])
        speech_after_db = (
            raw_speech_db + segment_dialogue_gain_db
            if np.any(segment_active)
            else -120.0
        )
        cap_gain_db = cap_dbfs - raw_music_db - safety_margin_db
        masked_excess_db, masked_fraction = _mask_stats_for_segment(
            masking, gates, start, end
        )
        if branch == "dense":
            target_snr_db = 8.0
            duck_db = (
                2.0 + 0.82 * masked_excess_db
                if masked_fraction > 0.0
                else 0.8
            )
            snr_gain_db = speech_after_db - raw_music_db - target_snr_db
            desired_gain_db = min(-duck_db, snr_gain_db)
            avoidance_depth_db = 8.0 if masked_fraction > 0.0 else 0.0
            processing = "sidechain_ducking_plus_frequency_avoidance"
        else:
            target_snr_db = 12.0
            fixed_duck_db = -8.0
            snr_gain_db = speech_after_db - raw_music_db - target_snr_db
            desired_gain_db = min(fixed_duck_db, snr_gain_db)
            avoidance_depth_db = 0.0
            processing = "bounded_fixed_ducking"
        accompaniment_gain_db = max(
            -42.0, min(0.0, desired_gain_db, cap_gain_db)
        )
        accompaniment_gains.append(float(accompaniment_gain_db))
        segments.append(
            {
                "start_sample": int(start),
                "end_sample": int(end),
                "start_s": start / sample_rate,
                "end_s": end / sample_rate,
                "dialogue_gain_db": segment_dialogue_gain_db,
                "accompaniment_gain_db": float(accompaniment_gain_db),
                "cap_gain_db": float(cap_gain_db),
                "snr_gain_db": float(snr_gain_db),
                "masked_excess_db": float(masked_excess_db),
                "masked_frame_fraction": float(masked_fraction),
                "frequency_avoidance_depth_db": float(avoidance_depth_db),
                "branch": branch,
                "processing": processing,
                "raw_accompaniment_dbfs": float(raw_music_db),
                "speech_after_gain_dbfs": float(speech_after_db),
            }
        )

    accompaniment_segment_gains = np.asarray(accompaniment_gains, dtype=np.float64)
    music_raw_curve, music_curve = smooth_segment_curve(
        accompaniment_segment_gains,
        bounds,
        length,
        sample_rate,
        ramp_s=ramp_s,
        max_slope_db_per_s=max_slope_db_per_s,
    )

    pre_segment_jumps = (
        np.abs(np.diff(accompaniment_segment_gains))
        if accompaniment_segment_gains.size > 1
        else np.zeros(0)
    )
    seam_report = {
        "max_pre_smooth_segment_jump_db": float(
            np.max(pre_segment_jumps) if pre_segment_jumps.size else 0.0
        ),
        "pre_smooth_jumps_over_0_25db": int(
            np.count_nonzero(pre_segment_jumps > 0.25)
        ),
        "max_post_smooth_step_db": float(
            np.max(np.abs(np.diff(music_curve))) if music_curve.size > 1 else 0.0
        ),
        "dialogue_max_slope_db_per_s": float(
            np.max(np.abs(np.diff(dialogue_curve))) * sample_rate
            if dialogue_curve.size > 1
            else 0.0
        ),
        "max_slope_db_per_s": float(
            max(
                np.max(np.abs(np.diff(music_curve))) if music_curve.size > 1 else 0.0,
                np.max(np.abs(np.diff(dialogue_curve)))
                if dialogue_curve.size > 1
                else 0.0,
            )
            * sample_rate
        ),
        "slope_limit_db_per_s": float(max_slope_db_per_s),
    }
    seam_report["passed"] = bool(
        seam_report["max_slope_db_per_s"] <= max_slope_db_per_s + 1e-6
    )
    return {
        "segments": segments,
        "dialogue_gain_db": float(dialogue_gain_db),
        "dialogue_segment_gains_db": dialogue_segment_gains,
        "accompaniment_segment_gains_db": accompaniment_segment_gains,
        "dialogue_curve_raw_db": dialogue_raw_curve,
        "dialogue_curve_db": dialogue_curve,
        "accompaniment_curve_raw_db": music_raw_curve,
        "accompaniment_curve_db": music_curve,
        "segment_samples": int(segment_samples),
        "constraints": {
            "target_dialogue_dbfs": target_dbfs,
            "accompaniment_max_dbfs": cap_dbfs,
            "safety_margin_db": float(safety_margin_db),
            "dialogue_gain_db_mean": float(np.mean(dialogue_segment_gains)),
            "dialogue_gain_min_db": float(np.min(dialogue_segment_gains)),
            "dialogue_gain_max_db": float(np.max(dialogue_segment_gains)),
            "accompaniment_gain_min_db": float(np.min(accompaniment_segment_gains)),
            "accompaniment_gain_max_db": float(np.max(accompaniment_segment_gains)),
            "accompaniment_gains_nonpositive": bool(
                np.all(accompaniment_segment_gains <= 1e-9)
            ),
            "cap_respected_during_solve": bool(
                np.all(
                    accompaniment_segment_gains
                    <= np.asarray(
                        [segment["cap_gain_db"] for segment in segments], dtype=np.float64
                    )
                    + 1e-9
                )
            ),
        },
        "smoothing_difference": {
            "accompaniment_max_abs_db": float(
                np.max(np.abs(music_curve - music_raw_curve))
                if music_curve.size
                else 0.0
            ),
            "accompaniment_rms_db": float(
                np.sqrt(np.mean((music_curve - music_raw_curve) ** 2))
                if music_curve.size
                else 0.0
            ),
            "dialogue_max_abs_db": float(
                np.max(np.abs(dialogue_curve - dialogue_raw_curve))
                if dialogue_curve.size
                else 0.0
            ),
        },
        "seam_report": seam_report,
    }


def mix_chapter(
    root: str | Path,
    chapter: dict[str, Any],
    *,
    frame_size: int = DEFAULT_FRAME_SIZE,
    hop_size: int = DEFAULT_HOP_SIZE,
    speech_band_hz=DEFAULT_SPEECH_BAND_HZ,
) -> dict[str, Any]:
    root = Path(root)
    sample_rate = int(chapter["sample_rate"])
    dialogue = load_array(root, str(chapter["dialogue_path"]))
    gates = build_gates(
        chapter,
        sample_rate=sample_rate,
        frame_size=frame_size,
        hop_size=hop_size,
        dialogue=dialogue,
    )
    masking_before = estimate_masking(
        root,
        chapter,
        dialogue,
        gates,
        sample_rate=sample_rate,
        frame_size=frame_size,
        hop_size=hop_size,
        speech_band_hz=speech_band_hz,
    )
    accompaniment_raw = np.asarray(masking_before["accompaniment"], dtype=np.float64)
    gains = solve_gains(chapter, dialogue, accompaniment_raw, gates, masking_before)
    bins = speech_band_bins(sample_rate, frame_size, speech_band_hz)

    accompaniment_avoided = apply_frequency_avoidance(
        accompaniment_raw,
        np.asarray(masking_before["masked"], dtype=bool),
        bins,
        depth_db=(
            max(segment["frequency_avoidance_depth_db"] for segment in gains["segments"])
            if masking_before["branch"] == "dense"
            else 0.0
        ),
        frame_size=frame_size,
        hop_size=hop_size,
    )
    dialogue_out = dialogue * amp_from_db(gains["dialogue_curve_db"])
    accompaniment_out = accompaniment_avoided * amp_from_db(
        gains["accompaniment_curve_db"]
    )
    masking_after = estimate_masking(
        root,
        chapter,
        dialogue,
        gates,
        sample_rate=sample_rate,
        frame_size=frame_size,
        hop_size=hop_size,
        speech_band_hz=speech_band_hz,
        accompaniment=accompaniment_out,
        verify_analytic=False,
    )

    active_samples = active_sample_mask(chapter)
    dialogue_level_db = rms_dbfs(dialogue_out, active_samples)
    accompaniment_level_db = rms_dbfs(accompaniment_out)
    master_stem = dialogue_out + accompaniment_out
    target_dbfs = float(chapter["target_dialogue_dbfs"])
    cap_dbfs = float(chapter["accompaniment_max_dbfs"])
    loudness_ok = (
        abs(dialogue_level_db - target_dbfs) <= DEFAULT_LOUDNESS_TOLERANCE_DB
    )
    cap_ok = accompaniment_level_db <= cap_dbfs + DEFAULT_CAP_TOLERANCE_DB
    peak_ok = peak_dbfs(master_stem) <= -0.1
    clarity_before = masking_snr_db(masking_before)
    clarity_after = masking_snr_db(masking_after)
    stats = {
        "dialogue_loudness_dbfs": float(dialogue_level_db),
        "dialogue_target_dbfs": target_dbfs,
        "dialogue_loudness_error_db": float(dialogue_level_db - target_dbfs),
        "dialogue_peak_dbfs": peak_dbfs(dialogue_out),
        "accompaniment_level_dbfs": float(accompaniment_level_db),
        "accompaniment_max_dbfs": cap_dbfs,
        "accompaniment_cap_margin_db": float(cap_dbfs - accompaniment_level_db),
        "master_peak_dbfs": peak_dbfs(master_stem),
        "masked_ratio_before": float(masking_before["masked_ratio"]),
        "masked_ratio_after": float(masking_after["masked_ratio"]),
        "masked_intervals_before": len(masking_before["masked_intervals"]),
        "masked_intervals_after": len(masking_after["masked_intervals"]),
        "clarity_snr_before_db": float(clarity_before),
        "clarity_snr_after_db": float(clarity_after),
        "clarity_improvement_db": float(clarity_after - clarity_before),
        "loudness_ok": bool(loudness_ok),
        "accompaniment_cap_ok": bool(cap_ok),
        "peak_ok": bool(peak_ok),
        "passed": bool(loudness_ok and cap_ok and peak_ok and gates["pause_preserved"]),
        "loudness_metric": LOUDNESS_METRIC,
        "accompaniment_metric": ACCOMPANIMENT_METRIC,
    }
    failures: list[str] = []
    if not loudness_ok:
        failures.append("dialogue_loudness")
    if not cap_ok:
        failures.append("accompaniment_cap")
    if not peak_ok:
        failures.append("master_peak")
    if not gates["pause_preserved"]:
        failures.append("pause_gate")
    stats["failure_reasons"] = failures

    return {
        "dialogue": dialogue,
        "dialogue_out": dialogue_out,
        "accompaniment_raw": accompaniment_raw,
        "accompaniment_avoided": accompaniment_avoided,
        "accompaniment_out": accompaniment_out,
        "master_stem": master_stem,
        "gates": gates,
        "masking_before": masking_before,
        "masking_after": masking_after,
        "gains": gains,
        "stats": stats,
    }
