"""Event feature extraction, modulation decision, and template matching."""

from __future__ import annotations

import math

import numpy as np

from .features import EPS


BAND_LABELS = ["0-250Hz", "250-800Hz", "800-2000Hz", "2000Hz-Nyquist"]


def _moving_average(values: np.ndarray, width: int) -> np.ndarray:
    width = max(1, min(int(width), len(values)))
    if width <= 1 or len(values) == 0:
        return values.copy()
    kernel = np.ones(width, dtype=np.float64) / width
    padded = np.pad(values, (width // 2, width - 1 - width // 2), mode="edge")
    return np.convolve(padded, kernel, mode="valid")[: len(values)]


def _envelope_peaks(
    envelope_db: np.ndarray,
    sample_rate: int,
    hop_length: int,
    analysis: dict,
) -> list[int]:
    if len(envelope_db) < 3:
        return []
    smooth = _moving_average(envelope_db, int(analysis["envelope_smooth_frames"]))
    prominence = float(analysis["envelope_peak_prominence_db"])
    baseline = float(np.median(smooth))
    candidates = []
    for index in range(1, len(smooth) - 1):
        if smooth[index] >= smooth[index - 1] and smooth[index] > smooth[index + 1]:
            if smooth[index] - baseline >= prominence:
                candidates.append(index)
    min_distance = max(
        1,
        int(round(float(analysis["envelope_peak_min_distance_seconds"]) * sample_rate / hop_length)),
    )
    selected: list[int] = []
    for index in sorted(candidates, key=lambda item: smooth[item], reverse=True):
        if all(abs(index - existing) >= min_distance for existing in selected):
            selected.append(index)
    return sorted(selected)


def _event_band_profile(
    band_profile: np.ndarray, energy_db: np.ndarray, start: int, end: int
) -> np.ndarray:
    if end < start:
        return np.full(4, 0.25, dtype=np.float64)
    local_energy = energy_db[start : end + 1]
    local_bands = band_profile[start : end + 1]
    if len(local_energy) == 0:
        return np.full(4, 0.25, dtype=np.float64)
    threshold = float(np.quantile(local_energy, 0.80))
    mask = local_energy >= threshold
    profile = np.mean(local_bands[mask], axis=0)
    profile = np.maximum(profile, 0.0)
    return profile / max(float(np.sum(profile)), EPS)


def _direction(value: float, reference: float, scale: float) -> float:
    return min(abs(value - reference) / max(scale, EPS), 1.0)


def _period_cost(actual: float, reference: float) -> float:
    if reference <= 0 and actual <= 0:
        return 0.0
    if reference <= 0 or actual <= 0:
        return 0.75
    return min(abs(math.log(max(actual, 0.02) / max(reference, 0.02))) / math.log(2.0), 1.0)


def match_template(event: dict, templates: list[dict], analysis: dict) -> dict:
    best: dict | None = None
    for template in templates:
        reference = template["reference"]
        weights = template.get("weights", {})
        ref_bands = np.asarray(reference["band_profile"], dtype=np.float64)
        ref_bands = ref_bands / max(float(np.sum(ref_bands)), EPS)
        band_cost = 0.5 * float(np.sum(np.abs(event["band_profile"] - ref_bands)))
        period_cost = _period_cost(float(event["rhythm_period_s"]), float(reference.get("rhythm_period_s", 0.0)))
        duration_cost = _direction(
            float(event["duration_s"]),
            float(reference["duration_s"]),
            max(float(reference["duration_s"]), 0.2),
        )
        harmonicity_cost = _direction(
            float(event["harmonicity"]), float(reference["harmonicity"]), 0.5
        )
        crest_cost = _direction(float(event["crest_db"]), float(reference["crest_db"]), 14.0)
        rate_cost = _direction(
            float(event["modulation_rate_hz"]),
            float(reference["modulation_rate_hz"]),
            max(float(reference["modulation_rate_hz"]), 0.5),
        )
        cost = (
            float(weights.get("band", 1.0)) * band_cost
            + float(weights.get("period", 0.5)) * period_cost
            + float(weights.get("duration", 0.5)) * duration_cost
            + float(weights.get("harmonicity", 0.5)) * harmonicity_cost
            + float(weights.get("crest", 0.5)) * crest_cost
            + float(weights.get("rate", 0.5)) * rate_cost
        )
        total_weight = sum(
            float(weights.get(key, default))
            for key, default in (
                ("band", 1.0),
                ("period", 0.5),
                ("duration", 0.5),
                ("harmonicity", 0.5),
                ("crest", 0.5),
                ("rate", 0.5),
            )
        )
        normalized_cost = cost / max(total_weight, EPS)
        candidate = {
            "template_id": template["template_id"],
            "event_type": template["event_type"],
            "label_zh": template.get("label_zh", template["event_type"]),
            "modulation_type": template.get("modulation_type", "transient"),
            "match_cost": round(float(normalized_cost), 6),
            "cost_components": {
                "band": round(band_cost, 6),
                "period": round(period_cost, 6),
                "duration": round(duration_cost, 6),
                "harmonicity": round(harmonicity_cost, 6),
                "crest": round(crest_cost, 6),
                "rate": round(rate_cost, 6),
            },
        }
        if best is None or candidate["match_cost"] < best["match_cost"]:
            best = candidate
            best["_total_weight"] = total_weight
    if best is None:
        raise ValueError("empty template set")
    best.pop("_total_weight", None)
    return best


def describe_event(
    event: dict,
    features: dict,
    sample_rate: int,
    analysis: dict,
    templates: list[dict],
) -> dict:
    start = int(event["start_frame"])
    end = int(event["end_frame"])
    peak = int(event["peak_frame"])
    energy_db = features["energy_db"][start : end + 1]
    flatness = features["flatness"][start : end + 1]
    harmonicity = features["harmonicity"][start : end + 1]
    if len(energy_db) == 0:
        energy_db = np.array([-120.0])
        flatness = np.array([1.0])
        harmonicity = np.array([0.0])

    duration_s = max(
        float(event["end_sample"] - event["start_sample"]) / sample_rate,
        int(analysis["hop_length"]) / sample_rate,
    )
    envelope = _moving_average(energy_db, int(analysis["envelope_smooth_frames"]))
    peaks = _envelope_peaks(
        energy_db, sample_rate, int(analysis["hop_length"]), analysis
    )
    if len(peaks) >= 2:
        peak_times = np.asarray(peaks, dtype=np.float64) * float(analysis["hop_length"]) / sample_rate
        intervals = np.diff(peak_times)
        rhythm_period_s = float(np.median(intervals[intervals > 0])) if np.any(intervals > 0) else 0.0
        modulation_rate_hz = float((len(peaks) - 1) / max(peak_times[-1] - peak_times[0], EPS))
    else:
        rhythm_period_s = 0.0
        modulation_rate_hz = float(len(peaks) / duration_s) if peaks else 0.0

    top_mask = energy_db >= float(np.quantile(energy_db, 0.80))
    harmonicity_value = float(np.median(harmonicity[top_mask])) if np.any(top_mask) else float(np.median(harmonicity))
    flatness_value = float(np.median(flatness[top_mask])) if np.any(top_mask) else float(np.median(flatness))
    crest_db = float(np.max(energy_db) - np.median(energy_db))
    envelope_std_db = float(np.std(envelope))
    envelope_span_db = float(
        np.quantile(envelope, 0.95) - np.quantile(envelope, 0.05)
    )
    band_profile = _event_band_profile(
        features["band_profile"], features["energy_db"], start, end
    )
    background_db = float(np.median(features["noise_floor_db"][start : end + 1]))
    energy_contrast_db = float(np.median(energy_db) - background_db)

    transient_threshold = max(float(analysis["transient_fluctuation_rate_hz"]), EPS)
    steady_min_duration = float(analysis["steady_min_duration_seconds"])
    rate_score = min(modulation_rate_hz / transient_threshold, 1.0)
    crest_score = min(max(crest_db, 0.0) / 12.0, 1.0)
    tonal_score = min(max(harmonicity_value, 0.0), 1.0)
    stable_duration_score = 1.0 if duration_s >= steady_min_duration else 0.4
    span_score = min(max(envelope_span_db / 12.0, 0.0), 1.0)
    transient_evidence = (
        0.44 * rate_score
        + 0.23 * crest_score
        + 0.10 * (1.0 - tonal_score)
        + 0.23 * span_score
    )
    steady_evidence = (
        0.31 * (1.0 - rate_score)
        + 0.22 * (1.0 - crest_score)
        + 0.29 * tonal_score
        + 0.18 * (1.0 - span_score)
    ) * stable_duration_score
    steady_shape_ok = (
        duration_s >= steady_min_duration
        and envelope_span_db <= float(analysis["steady_max_envelope_span_db"])
    )
    if not steady_shape_ok:
        transient_evidence = max(transient_evidence, 0.70)
        steady_evidence = min(steady_evidence, 0.30)
    is_steady = steady_evidence > transient_evidence
    modulation_type = "steady" if is_steady else "transient"
    margin = abs(steady_evidence - transient_evidence)
    modulation_confidence = float(np.clip(0.52 + 0.48 * margin / max(steady_evidence + transient_evidence, EPS), 0.52, 0.99))

    descriptor = {
        "band_profile": band_profile,
        "dominant_band_index": int(np.argmax(band_profile)),
        "dominant_band": BAND_LABELS[int(np.argmax(band_profile))],
        "duration_s": float(duration_s),
        "rhythm_period_s": float(rhythm_period_s),
        "modulation_rate_hz": float(modulation_rate_hz),
        "harmonicity": float(harmonicity_value),
        "flatness": float(flatness_value),
        "crest_db": float(crest_db),
        "envelope_std_db": float(envelope_std_db),
        "energy_contrast_db": float(energy_contrast_db),
        "background_db": float(background_db),
        "peak_energy_db": float(energy_db[peak - start]) if 0 <= peak - start < len(energy_db) else float(np.max(energy_db)),
        "envelope_peak_count": int(len(peaks)),
    }
    template_match = match_template(descriptor, templates, analysis)
    template_confidence = float(np.clip(1.0 - template_match["match_cost"], 0.15, 0.99))
    final_confidence = float(
        np.clip(0.36 * modulation_confidence + 0.64 * template_confidence, 0.05, 0.99)
    )

    output = dict(event)
    output.update(
        {
            "modulation_type": modulation_type,
            "modulation_confidence": round(modulation_confidence, 5),
            "event_type": template_match["event_type"],
            "template_id": template_match["template_id"],
            "label_zh": template_match["label_zh"],
            "template_match_cost": template_match["match_cost"],
            "template_cost_components": template_match["cost_components"],
            "confidence": round(final_confidence, 5),
            "evidence": {
                "modulation_type": modulation_type,
                "envelope_fluctuation_rate_hz": round(modulation_rate_hz, 5),
                "envelope_crest_db": round(crest_db, 5),
                "envelope_std_db": round(envelope_std_db, 5),
                "envelope_span_db": round(envelope_span_db, 5),
                "harmonicity": round(harmonicity_value, 5),
                "spectral_flatness": round(flatness_value, 5),
                "rhythm_period_s": round(rhythm_period_s, 5),
                "transient_score": round(transient_evidence, 5),
                "steady_score": round(steady_evidence, 5),
            },
            "band_profile": [round(float(value), 6) for value in band_profile],
            "dominant_band": descriptor["dominant_band"],
            "duration_s": round(duration_s, 6),
            "rhythm_period_s": round(rhythm_period_s, 6),
            "modulation_rate_hz": round(modulation_rate_hz, 6),
            "harmonicity": round(harmonicity_value, 6),
            "flatness": round(flatness_value, 6),
            "crest_db": round(crest_db, 6),
            "envelope_span_db": round(envelope_span_db, 6),
            "energy_contrast_db": round(energy_contrast_db, 6),
            "background_db": round(background_db, 6),
            "envelope_peak_count": int(len(peaks)),
        }
    )
    return output


def analyze_detected_events(
    events: list[dict],
    features: dict,
    sample_rate: int,
    analysis: dict,
    templates: list[dict],
) -> list[dict]:
    return [
        describe_event(event, features, sample_rate, analysis, templates)
        for event in events
    ]
