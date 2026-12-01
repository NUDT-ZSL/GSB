from __future__ import annotations

from typing import Any

import numpy as np

from .features import FrameFeatures, compute_frame_features, rolling_std
from .util import clamp


DETECTION_DEFAULTS: dict[str, Any] = {
    "enter_threshold": 0.42,
    "exit_threshold": 0.27,
    "unknown_enter_threshold": 0.46,
    "merge_gap_s": 0.45,
    "merge_gap_s_by_type": {
        "alarm": 0.60,
        "voice": 1.50,
        "impact": 0.55,
        "water": 1.20,
        "unknown": 0.60,
    },
    "enter_threshold_by_type": {
        "alarm": 0.42,
        "voice": 0.22,
        "water": 0.30,
        "impact": 0.56,
        "unknown": 0.34,
    },
    "max_hysteresis_extend_s": 0.30,
    "min_duration_s": {
        "alarm": 0.35,
        "voice": 0.50,
        "impact": 0.10,
        "water": 0.35,
        "unknown": 0.35,
    },
}


def _clip01(value: np.ndarray | float) -> np.ndarray | float:
    return np.clip(value, 0.0, 1.0)


def compute_frame_scores(features: FrameFeatures) -> dict[str, np.ndarray]:
    f = features
    noise_floor_db = float(np.percentile(f.rms_db, 18))
    energy = _clip01((f.rms_db - noise_floor_db - 3.0) / 10.0)
    rms_delta_db = np.diff(f.rms_db, prepend=f.rms_db[0])
    onset = _clip01((rms_delta_db - 3.0) / 12.0)
    peak_stability = _clip01(1.0 - rolling_std(f.peak_frequency_hz, 7) / 180.0)

    low_500 = f.band_ratio[:, 0:3].sum(axis=1)
    speech_band = f.band_ratio[:, 2:6].sum(axis=1)
    water_band = f.band_ratio[:, 3:8].sum(axis=1)

    water_flat_gate = _clip01((f.flatness - 0.16) / 0.22)
    water_flat = _clip01((f.flatness - 0.22) / 0.42)
    water_band_score = _clip01((water_band - 0.42) / 0.34)
    water_centroid = _clip01((f.centroid_hz - 600.0) / 1800.0) * _clip01((7200.0 - f.centroid_hz) / 2600.0)
    water_zcr = _clip01((f.zcr - 0.035) / 0.08) * _clip01((0.42 - f.zcr) / 0.16)
    score_water = energy * water_flat_gate * (
        0.34 * water_flat + 0.34 * water_band_score + 0.16 * water_centroid + 0.16 * water_zcr
    )

    impact_low = _clip01((low_500 - 0.22) / 0.46)
    impact_centroid = _clip01((620.0 - f.centroid_hz) / 420.0)
    impact_flat = _clip01((0.38 - f.flatness) / 0.24)
    impact_zcr = _clip01((0.20 - f.zcr) / 0.12)
    impact_low_gate = _clip01((low_500 - 0.35) / 0.35)
    impact_freq_gate = _clip01((620.0 - f.centroid_hz) / 420.0)
    score_impact = energy * impact_low_gate * impact_freq_gate * (
        0.28 * impact_low + 0.24 * impact_centroid + 0.20 * impact_flat
        + 0.13 * impact_zcr + 0.15 * onset
    )

    alarm_narrow_gate = _clip01((f.narrow_ratio - 0.45) / 0.20)
    alarm_freq_gate = _clip01((f.peak_frequency_hz - 500.0) / 250.0) * _clip01(
        (1800.0 - f.peak_frequency_hz) / 450.0
    )
    alarm_flat_gate = _clip01((0.18 - f.flatness) / 0.12)
    alarm_narrow = _clip01((f.narrow_ratio - 0.32) / 0.42)
    alarm_flat = _clip01((0.32 - f.flatness) / 0.22)
    alarm_freq = _clip01((f.peak_frequency_hz - 480.0) / 320.0) * _clip01(
        (2300.0 - f.peak_frequency_hz) / 650.0
    )
    alarm_harm = _clip01((f.harmonicity - 0.38) / 0.42)
    score_alarm = energy * alarm_narrow_gate * alarm_freq_gate * alarm_flat_gate * (
        0.30 * alarm_narrow + 0.20 * alarm_flat + 0.20 * alarm_freq
        + 0.15 * alarm_harm + 0.15 * peak_stability
    )

    voice_narrow_gate = _clip01((0.62 - f.narrow_ratio) / 0.25)
    voice_harm_gate = _clip01((f.harmonicity - 0.35) / 0.25)
    voice_harm = _clip01((f.harmonicity - 0.42) / 0.38)
    voice_band = _clip01((speech_band - 0.38) / 0.34)
    voice_flat = _clip01((f.flatness - 0.04) / 0.18) * _clip01((0.68 - f.flatness) / 0.25)
    voice_zcr = _clip01((f.zcr - 0.025) / 0.08) * _clip01((0.28 - f.zcr) / 0.10)
    voice_centroid = _clip01((f.centroid_hz - 250.0) / 700.0) * _clip01((3800.0 - f.centroid_hz) / 1200.0)
    score_voice = energy * (0.25 + 0.75 * voice_narrow_gate) * (0.35 + 0.65 * voice_harm_gate) * (
        0.34 * voice_harm + 0.30 * voice_band + 0.16 * voice_flat
        + 0.10 * voice_zcr + 0.10 * voice_centroid
    )

    known_max = np.maximum.reduce([score_water, score_impact, score_alarm, score_voice])
    residual_energy = energy
    score_unknown = residual_energy

    return {
        "water": score_water,
        "impact": score_impact,
        "alarm": score_alarm,
        "voice": score_voice,
        "unknown": score_unknown,
        "_known_max": known_max,
        "_noise_floor_db": np.full(len(f.rms_db), noise_floor_db),
        "_energy": energy,
    }


def _strong_runs(score: np.ndarray, threshold: float) -> list[tuple[int, int]]:
    strong = score >= threshold
    runs: list[tuple[int, int]] = []
    start = None
    for index, active in enumerate(strong):
        if active and start is None:
            start = index
        elif not active and start is not None:
            runs.append((start, index - 1))
            start = None
    if start is not None:
        runs.append((start, len(score) - 1))
    return runs


def aggregate_score_intervals(
    event_type: str,
    score: np.ndarray,
    features: FrameFeatures,
    detection_config: dict[str, Any],
) -> list[dict[str, Any]]:
    enter_default = float(detection_config.get("enter_threshold", DETECTION_DEFAULTS["enter_threshold"]))
    enter = float(detection_config.get("enter_threshold_by_type", {}).get(event_type, enter_default))
    exit_threshold = float(detection_config.get("exit_threshold", DETECTION_DEFAULTS["exit_threshold"]))
    merge_gap_s = float(
        detection_config.get("merge_gap_s_by_type", {}).get(
            event_type, detection_config.get("merge_gap_s", DETECTION_DEFAULTS["merge_gap_s"])
        )
    )
    max_extend_s = float(detection_config.get("max_hysteresis_extend_s", 0.30))
    min_duration_s = float(detection_config["min_duration_s"].get(event_type, 0.25))
    hop_s = features.hop_len / features.sample_rate
    frame_len_s = features.frame_len / features.sample_rate
    max_extend_frames = int(round(max_extend_s / hop_s))
    merge_gap_frames = int(np.ceil(merge_gap_s / hop_s))

    raw_runs = _strong_runs(score, enter)
    expanded: list[list[int]] = []
    for left, right in raw_runs:
        extend_left = 0
        while left > 0 and extend_left < max_extend_frames and score[left - 1] >= exit_threshold:
            left -= 1
            extend_left += 1
        extend_right = 0
        while right < len(score) - 1 and extend_right < max_extend_frames and score[right + 1] >= exit_threshold:
            right += 1
            extend_right += 1
        expanded.append([left, right])

    expanded.sort(key=lambda item: item[0])
    merged: list[list[int]] = []
    for left, right in expanded:
        if not merged:
            merged.append([left, right])
            continue
        previous_left, previous_right = merged[-1]
        gap_frames = left - previous_right - 1
        if gap_frames <= merge_gap_frames:
            merged[-1] = [previous_left, max(previous_right, right)]
        else:
            merged.append([left, right])

    events: list[dict[str, Any]] = []
    for left, right in merged:
        start_s = float(features.frame_starts_s[left])
        end_s = float(features.frame_starts_s[right] + frame_len_s)
        duration_s = end_s - start_s
        if duration_s < min_duration_s:
            continue
        indices = np.arange(left, right + 1)
        segment_scores = score[indices]
        peak_index_local = int(np.argmax(segment_scores))
        peak_index = int(indices[peak_index_local])
        weights = segment_scores + 0.10
        weighted_band_ratio = np.average(features.band_ratio[indices], axis=0, weights=weights)
        band_index = int(np.argmax(weighted_band_ratio))
        peak_score = float(score[peak_index])
        mean_score = float(np.mean(segment_scores))
        confidence = clamp(0.48 * mean_score + 0.32 * peak_score + 0.20 * float(np.mean(segment_scores >= enter)))
        events.append(
            {
                "event_type": event_type,
                "start_s": round(start_s, 6),
                "end_s": round(end_s, 6),
                "duration_s": round(duration_s, 6),
                "frame_left": int(left),
                "frame_right": int(right),
                "peak_band_index": band_index,
                "peak_band_label": features.band_names[band_index],
                "peak_band_low_hz": float(features.band_edges_hz[band_index]),
                "peak_band_high_hz": float(features.band_edges_hz[band_index + 1]),
                "peak_frequency_hz": round(float(features.peak_frequency_hz[peak_index]), 2),
                "mean_flatness": round(float(np.mean(features.flatness[indices])), 5),
                "mean_zcr": round(float(np.mean(features.zcr[indices])), 5),
                "mean_centroid_hz": round(float(np.mean(features.centroid_hz[indices])), 2),
                "mean_narrow_ratio": round(float(np.mean(features.narrow_ratio[indices])), 5),
                "mean_harmonicity": round(float(np.mean(features.harmonicity[indices])), 5),
                "mean_rms_db": round(float(np.mean(features.rms_db[indices])), 3),
                "peak_frame_rms_db": round(float(np.max(features.rms_db[indices])), 3),
                "score_mean": round(mean_score, 5),
                "score_peak": round(peak_score, 5),
                "detection_confidence": round(confidence, 4),
                "frame_indices": indices,
            }
        )
    return events


def _detect_unknown_residual(
    features: FrameFeatures,
    scores: dict[str, np.ndarray],
    known_events: list[dict[str, Any]],
    detection_config: dict[str, Any],
) -> list[dict[str, Any]]:
    covered = np.zeros(len(features.frame_centers_s), dtype=bool)
    for event in known_events:
        covered |= (features.frame_centers_s >= event["start_s"] - 0.05) & (
            features.frame_centers_s <= event["end_s"] + 0.05
        )
    noise_floor = float(np.percentile(features.rms_db, 18))
    residual_mask = (~covered) & (features.rms_db > noise_floor + 5.0)
    residual_score = np.where(residual_mask, scores["_energy"], 0.0)
    config = dict(detection_config)
    config["enter_threshold"] = float(detection_config.get("unknown_enter_threshold", 0.46))
    events = aggregate_score_intervals("unknown", residual_score, features, config)
    for event in events:
        event["review_reason"] = "高能量残余帧未达到四类动作声评分阈值，频谱形态不满足已知先验"
    return events


def refine_event_morphology(events: list[dict[str, Any]], features: FrameFeatures) -> list[dict[str, Any]]:
    """Apply event-level temporal morphology checks to frame-level candidates."""
    rms_delta_db = np.diff(features.rms_db, prepend=features.rms_db[0])
    refined: list[dict[str, Any]] = []
    for event in events:
        indices = event.get("frame_indices")
        if indices is not None and len(indices):
            rms_values = features.rms_db[indices]
            prominence_db = float(np.max(rms_values) - np.median(rms_values))
            strong_onsets = int(np.sum(rms_delta_db[indices] > 6.0))
            event["envelope_prominence_db"] = round(prominence_db, 3)
            event["strong_onset_frames"] = strong_onsets
            if (
                event["event_type"] == "impact"
                and event["duration_s"] > 0.40
                and prominence_db < 5.0
                and strong_onsets < 2
            ):
                event["refined_from_type"] = "impact"
                event["event_type"] = "unknown"
                event["review_reason"] = (
                    f"低频能量连续且包络峰值-中位差仅 {prominence_db:.1f} dB、"
                    f"强起音帧 {strong_onsets} 个，不符合短促破拆冲击形态"
                )
        refined.append(event)
    return refined


def detect_events(
    audio: np.ndarray,
    sample_rate: int,
    features: FrameFeatures | None = None,
    detection_config: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, np.ndarray], FrameFeatures]:
    config = dict(DETECTION_DEFAULTS)
    if detection_config:
        config.update(detection_config)
    frame_features = features or compute_frame_features(audio, sample_rate)
    scores = compute_frame_scores(frame_features)

    events: list[dict[str, Any]] = []
    for event_type in ("alarm", "voice", "impact", "water"):
        events.extend(aggregate_score_intervals(event_type, scores[event_type], frame_features, config))
    events.extend(_detect_unknown_residual(frame_features, scores, events, config))
    events = refine_event_morphology(events, frame_features)
    events.sort(key=lambda event: (event["start_s"], event["end_s"], event["event_type"]))
    for index, event in enumerate(events, start=1):
        event["event_id"] = f"EV-{index:03d}"
        event["start_sample"] = int(round(event["start_s"] * sample_rate))
        event["end_sample"] = int(round(event["end_s"] * sample_rate))
        segment = audio[:, event["start_sample"]:event["end_sample"]]
        if segment.size:
            event["peak_amplitude"] = round(float(np.max(np.abs(segment))), 6)
            event["segment_rms"] = round(float(np.sqrt(np.mean(segment**2))), 6)
        else:
            event["peak_amplitude"] = 0.0
            event["segment_rms"] = 0.0
        event.pop("frame_indices", None)
    return events, scores, frame_features
