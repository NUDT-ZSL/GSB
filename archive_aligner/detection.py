"""Multi-band spectral-flux onset detection and event evidence."""

from __future__ import annotations

from typing import Any

import numpy as np

from .util import rounded


BAND_NAMES = ["sub_low", "low", "low_mid", "mid", "high_mid", "high"]


def compute_stft(
    signal: np.ndarray, sample_rate: int, params: dict[str, Any]
) -> dict[str, Any]:
    window_size = int(params["stft_window"])
    hop = int(params["stft_hop"])
    if window_size < 8 or hop < 1:
        raise ValueError("invalid STFT window/hop")
    if signal.size == 0:
        signal = np.zeros(window_size, dtype=np.float64)
    pad = window_size // 2
    padded = np.pad(signal, (pad, pad), mode="constant")
    frame_count = int(np.ceil(float(signal.size) / hop)) + 1
    frame_starts = np.arange(frame_count, dtype=np.int64) * hop
    frames = np.empty((frame_count, window_size), dtype=np.float64)
    for index, start in enumerate(frame_starts):
        end = start + window_size
        if end <= padded.size:
            frames[index] = padded[start:end]
        else:
            segment = padded[start:]
            frames[index, : segment.size] = segment
    window = np.hanning(window_size)
    spectrum = np.abs(np.fft.rfft(frames * window[None, :], axis=1))
    spectrum /= max(float(np.sum(window)), 1.0)
    frequencies = np.fft.rfftfreq(window_size, d=1.0 / sample_rate)
    return {
        "spectrum": spectrum,
        "frequencies": frequencies,
        "frame_count": frame_count,
        "frame_starts": frame_starts,
        "frame_times_samples": frame_starts.copy(),
        "window": window,
        "window_size": window_size,
        "hop": hop,
        "pad": pad,
    }


def _band_slices(
    frequencies: np.ndarray, edges: list[float]
) -> list[slice]:
    nyquist = float(frequencies[-1])
    adjusted = [
        min(max(float(edge), 0.0), nyquist) for edge in edges
    ]
    if adjusted[0] > 0:
        adjusted[0] = 0.0
    if adjusted[-1] < nyquist:
        adjusted[-1] = nyquist
    slices: list[slice] = []
    for low, high in zip(adjusted[:-1], adjusted[1:]):
        start = int(np.searchsorted(frequencies, low, side="left"))
        stop = int(np.searchsorted(frequencies, high, side="right"))
        stop = max(stop, start + 1)
        slices.append(slice(start, min(stop, frequencies.size)))
    return slices


def multi_band_envelope(
    spectrum: np.ndarray,
    frequencies: np.ndarray,
    params: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, dict[str, np.ndarray], list[str]]:
    edges = list(params["band_edges_hz"])
    slices = _band_slices(frequencies, edges)
    names = BAND_NAMES[: len(slices)]
    if len(names) < len(slices):
        names = [f"band_{index}" for index in range(len(slices))]

    band_energies = np.vstack(
        [
            np.sqrt(np.sum(spectrum[:, band_slice] ** 2, axis=1) + 1.0e-12)
            for band_slice in slices
        ]
    ).T
    log_energy = np.log1p(8.0 * band_energies)
    differences = np.zeros_like(log_energy)
    differences[1:] = np.maximum(0.0, np.diff(log_energy, axis=0))

    high_activity = np.zeros(differences.shape[1], dtype=np.float64)
    for index in range(differences.shape[1]):
        column = differences[:, index]
        nonzero = column[column > 0]
        high_activity[index] = (
            float(np.percentile(nonzero, 88)) if nonzero.size else 0.0
        )
    common_floor = max(
        float(np.max(high_activity)) * 0.35 if high_activity.size else 0.0,
        1.0e-9,
    )
    normalized = np.zeros_like(differences)
    for index in range(differences.shape[1]):
        column = differences[:, index]
        scale = max(float(high_activity[index]), common_floor)
        normalized[:, index] = column / max(scale, 1.0e-9)

    # Low and mid bands carry most of the instrumental attack evidence here;
    # the high band remains useful for flute and transient articulation.
    weights = np.asarray([1.30, 1.35, 1.20, 1.05, 0.90, 0.75])[: len(names)]
    strength = np.sum(normalized * weights[None, :], axis=1) / float(np.sum(weights))
    scale = float(np.percentile(strength, 99.5))
    strength = np.clip(strength / max(scale, 1.0e-9), 0.0, 4.0)
    # A short asymmetric smoothing suppresses single-bin flux jitter without
    # erasing attacks separated by the configured minimum peak distance.
    kernel = np.asarray([0.15, 0.70, 0.15], dtype=np.float64)
    smoothed = np.convolve(strength, kernel, mode="same")
    smoothed[:1] = strength[:1]
    bands = {
        name: np.round(differences[:, index], 9)
        for index, name in enumerate(names)
    }
    return smoothed, normalized, bands, names


def adaptive_threshold(
    strength: np.ndarray, sample_rate: int, params: dict[str, Any]
) -> np.ndarray:
    window_seconds = float(params["adaptive_window_seconds"])
    hop = int(params["stft_hop"])
    window = max(5, int(round(window_seconds * sample_rate / hop)))
    if window % 2 == 0:
        window += 1
    half = window // 2
    floor_ratio = float(params["threshold_floor_ratio"])
    floor = max(0.0, floor_ratio * float(np.percentile(strength, 99.5)))
    mad_multiplier = float(params["threshold_mad_multiplier"])
    result = np.empty_like(strength)
    for index in range(strength.size):
        left = max(0, index - half)
        right = min(strength.size, index + half + 1)
        local = strength[left:right]
        median = float(np.median(local))
        mad = float(np.median(np.abs(local - median))) * 1.4826
        result[index] = max(floor, median + mad_multiplier * mad)
    return result


def _local_maxima(strength: np.ndarray, threshold: np.ndarray, neighborhood: int) -> list[int]:
    candidates: list[int] = []
    for index in range(strength.size):
        if strength[index] < threshold[index]:
            continue
        left = max(0, index - neighborhood)
        right = min(strength.size, index + neighborhood + 1)
        if strength[index] >= float(np.max(strength[left:right])):
            candidates.append(index)
    return candidates


def _peak_prominence(strength: np.ndarray, index: int, neighborhood: int) -> float:
    left = max(0, index - neighborhood * 3)
    right = min(strength.size, index + neighborhood * 3 + 1)
    local = strength[left:right]
    local_peak_index = index - left
    before = local[:local_peak_index]
    after = local[local_peak_index + 1 :]
    baselines = [float(strength[index])]
    if before.size:
        baselines.append(float(np.min(before)))
    if after.size:
        baselines.append(float(np.min(after)))
    baseline = min(baselines)
    return max(0.0, float(strength[index]) - baseline)


def _pitch_candidates(
    magnitude: np.ndarray,
    frequencies: np.ndarray,
    params: dict[str, Any],
) -> list[dict[str, Any]]:
    min_midi = int(params["pitch_min_midi"])
    max_midi = int(params["pitch_max_midi"])
    harmonic_count = int(params["pitch_harmonics"])
    nyquist = float(frequencies[-1])
    bin_width = float(frequencies[1] - frequencies[0]) if frequencies.size > 1 else 1.0
    candidates: list[dict[str, Any]] = []
    for midi in range(min_midi, max_midi + 1):
        frequency = 440.0 * 2.0 ** ((midi - 69) / 12.0)
        score = 0.0
        used = 0
        for harmonic in range(1, harmonic_count + 1):
            target = frequency * harmonic
            if target >= nyquist * 0.96:
                break
            lower = int(np.searchsorted(frequencies, target - 1.5 * bin_width))
            upper = int(np.searchsorted(frequencies, target + 1.5 * bin_width, side="right"))
            if upper <= lower:
                continue
            local = magnitude[lower:upper]
            score += float(np.max(local)) / (harmonic ** 0.35)
            used += 1
        if used:
            candidates.append(
                {
                    "frequency_hz": round(frequency, 6),
                    "midi": midi,
                    "score": score,
                    "used_harmonics": used,
                }
            )
    if not candidates:
        return []
    ordered = sorted(candidates, key=lambda item: item["score"], reverse=True)
    selected: list[dict[str, Any]] = []
    best = max(ordered[0]["score"], 1.0e-12)
    for candidate in ordered:
        if any(abs(candidate["midi"] - item["midi"]) <= 1 for item in selected):
            continue
        relative = candidate["score"] / best
        confidence = min(0.95, 0.95 * relative ** 0.6)
        selected.append(
            {
                "confidence": rounded(confidence, 6),
                "frequency_hz": candidate["frequency_hz"],
                "midi": int(candidate["midi"]),
                "score": rounded(candidate["score"], 6),
            }
        )
        if len(selected) >= 4:
            break
    return selected


def _spectral_features(
    magnitude: np.ndarray,
    frequencies: np.ndarray,
    band_flux: np.ndarray,
) -> tuple[dict[str, Any], dict[str, float], dict[str, float]]:
    total = float(np.sum(magnitude))
    centroid = (
        float(np.sum(frequencies * magnitude) / total) if total > 0 else 0.0
    )
    low_energy = float(np.sum(magnitude[frequencies < 900.0] ** 2))
    mid_energy = float(
        np.sum(magnitude[(frequencies >= 900.0) & (frequencies < 2700.0)] ** 2)
    )
    high_energy = float(np.sum(magnitude[frequencies >= 2700.0] ** 2))
    energy_sum = max(low_energy + mid_energy + high_energy, 1.0e-12)
    features = {
        "centroid_hz": rounded(centroid, 6),
        "high_ratio": rounded(high_energy / energy_sum, 6),
        "low_ratio": rounded(low_energy / energy_sum, 6),
        "mid_ratio": rounded(mid_energy / energy_sum, 6),
    }
    positive = np.maximum(band_flux, 0.0)
    total_flux = float(np.sum(positive))
    if total_flux <= 1.0e-12:
        shares = {name: 0.0 for name in BAND_NAMES}
    else:
        shares = {
            name: rounded(value / total_flux, 6)
            for name, value in zip(BAND_NAMES, positive.tolist())
        }
    bands = {
        name: rounded(value, 6)
        for name, value in zip(BAND_NAMES, band_flux.tolist())
    }
    return features, shares, bands


def detect_onsets(
    signal: np.ndarray, sample_rate: int, params: dict[str, Any]
) -> dict[str, Any]:
    stft = compute_stft(signal, sample_rate, params)
    spectrum = stft["spectrum"]
    frequencies = stft["frequencies"]
    strength, band_flux, bands_by_name, names = multi_band_envelope(
        spectrum, frequencies, params
    )
    threshold = adaptive_threshold(strength, sample_rate, params)
    neighborhood = int(params["peak_neighborhood_frames"])
    candidates = _local_maxima(strength, threshold, neighborhood)

    min_distance_frames = max(
        1,
        int(
            round(
                float(params["peak_min_distance_ms"])
                * sample_rate
                / 1000.0
                / stft["hop"]
            )
        ),
    )
    prominence_ratio = float(params["peak_prominence_ratio"])
    accepted: list[int] = []
    for candidate in candidates:
        if accepted and candidate - accepted[-1] < min_distance_frames:
            if strength[candidate] > strength[accepted[-1]]:
                accepted[-1] = candidate
            continue
        peak_excess = max(
            float(strength[candidate]) - float(threshold[candidate]), 0.0
        )
        if (
            _peak_prominence(strength, candidate, neighborhood)
            < prominence_ratio * peak_excess
        ):
            continue
        accepted.append(candidate)

    hop = stft["hop"]
    start_ratio = float(params["onset_start_threshold_ratio"])
    end_ratio = float(params["onset_end_threshold_ratio"])
    tail_frames = max(2, int(round(float(params["tail_suppression_ms"]) * sample_rate / 1000.0 / hop)))
    events: list[dict[str, Any]] = []
    for event_index, peak_frame in enumerate(accepted):
        peak_sample = int(peak_frame * hop)
        peak_intensity = float(strength[peak_frame])
        adaptive_value = float(threshold[peak_frame])

        previous_limit = accepted[event_index - 1] + 1 if event_index > 0 else 0
        start_limit = max(previous_limit, peak_frame - max(2, tail_frames // 3))
        start_frame = peak_frame
        local_threshold = adaptive_value * start_ratio
        for index in range(peak_frame - 1, start_limit - 1, -1):
            start_frame = index
            if strength[index] <= local_threshold:
                break

        next_limit = accepted[event_index + 1] if event_index + 1 < len(accepted) else strength.size - 1
        end_limit = min(next_limit, peak_frame + tail_frames)
        end_frame = peak_frame
        local_end_threshold = adaptive_value * end_ratio
        for index in range(peak_frame + 1, end_limit + 1):
            if strength[index] <= local_end_threshold:
                end_frame = index
                break
            end_frame = index

        feature_frame = min(spectrum.shape[0] - 1, peak_frame + 1)
        magnitude = spectrum[feature_frame]
        pitch_candidates = _pitch_candidates(magnitude, frequencies, params)
        flux_at_peak = band_flux[peak_frame]
        features, shares, bands = _spectral_features(
            magnitude, frequencies, flux_at_peak
        )
        events.append(
            {
                "adaptive_threshold": rounded(adaptive_value, 6),
                "band_shares": shares,
                "bands": bands,
                "duration_samples": int((end_frame - start_frame) * hop),
                "end_sample": int(end_frame * hop),
                "event_id": f"e{event_index:04d}",
                "kind": "note_onset",
                "peak_frame": int(peak_frame),
                "peak_intensity": rounded(peak_intensity, 6),
                "peak_sample": peak_sample,
                "pitch_candidates": pitch_candidates,
                "separation": "spectral_flux_local_maximum",
                "spectral_features": features,
                "start_sample": int(start_frame * hop),
            }
        )

    # A sustained low tone can create repeated narrowband flux maxima from
    # harmonic beating, even without a new note. Keep broad attacks and
    # genuine low-register entries, but reject narrow sub-low ripples that
    # occur during the tail of an accepted low onset.
    filtered_events: list[dict[str, Any]] = []
    last_retained_narrow_peak: int | None = None
    last_broad_low_peak: int | None = None
    broad_cooldown_samples = int(round(0.22 * sample_rate))
    narrow_merge_samples = int(round(0.50 * sample_rate))
    for event in events:
        low_share = (
            float(event["band_shares"].get("sub_low", 0.0))
            + float(event["band_shares"].get("low", 0.0))
        )
        other_share = max(
            0.0, 1.0 - low_share
        )
        narrow_low = (
            low_share > 0.94
            and other_share < 0.06
            and float(event["spectral_features"]["low_ratio"]) > 0.93
        )
        if narrow_low and bool(params.get("reject_narrowband_low", True)):
            peak = int(event["peak_sample"])
            too_close_to_broad = (
                last_broad_low_peak is not None
                and 0 < peak - last_broad_low_peak <= broad_cooldown_samples
            )
            too_close_to_narrow = (
                last_retained_narrow_peak is not None
                and 0 < peak - last_retained_narrow_peak <= narrow_merge_samples
            )
            if too_close_to_broad or too_close_to_narrow:
                continue
            last_retained_narrow_peak = peak
        elif other_share > 0.08:
            last_broad_low_peak = int(event["peak_sample"])
            last_retained_narrow_peak = None
        filtered_events.append(event)
    # Reject a weak narrowband pre-echo immediately before a broad attack.
    pre_echo_filtered: list[dict[str, Any]] = []
    for index, event in enumerate(filtered_events):
        if index + 1 < len(filtered_events):
            following = filtered_events[index + 1]
            gap = int(following["peak_sample"]) - int(event["peak_sample"])
            following_low = (
                float(following["band_shares"].get("sub_low", 0.0))
                + float(following["band_shares"].get("low", 0.0))
            )
            if (
                0 < gap <= int(round(0.08 * sample_rate))
                and float(event["peak_intensity"])
                <= 0.25 * float(following["peak_intensity"])
                and float(event["band_shares"].get("sub_low", 0.0))
                + float(event["band_shares"].get("low", 0.0))
                > 0.80
                and 1.0 - following_low > 0.08
            ):
                continue
        pre_echo_filtered.append(event)
    events = pre_echo_filtered
    events = filtered_events
    for index, event in enumerate(events):
        event["event_id"] = f"e{index:04d}"

    # Evidence-based beat candidate annotation. Weak attacks immediately
    # preceding a stronger attack are treated as ornaments/subdivisions.
    beat_window_samples = int(round(0.30 * sample_rate))
    for index, event in enumerate(events):
        following = None
        following_max = None
        for candidate in events[index + 1 :]:
            if candidate["peak_sample"] - event["peak_sample"] <= beat_window_samples:
                if following is None:
                    following = candidate
                if (
                    following_max is None
                    or candidate["peak_intensity"] > following_max["peak_intensity"]
                ):
                    following_max = candidate
                continue
            break
        stronger_nearby = None
        if following_max is not None:
            ratio_to_max = float(event["peak_intensity"]) / max(
                float(following_max["peak_intensity"]), 1.0e-12
            )
            if (
                ratio_to_max <= 0.92
                and following_max["peak_sample"] - event["peak_sample"]
                > int(round(0.020 * sample_rate))
            ):
                stronger_nearby = following_max
        strength_ratio = (
            float(event["peak_intensity"])
            / max(float((stronger_nearby or following)["peak_intensity"]), 1.0e-12)
            if (stronger_nearby or following) is not None
            else 1.0
        )
        beat_candidate = True
        reason = "accepted_onset"
        if stronger_nearby is not None:
            beat_candidate = False
            reason = "ornament_or_weak_subdivision_before_stronger_onset"
        event["_beat_candidate"] = beat_candidate
        event["_beat_candidate_reason"] = reason
        event["_strength_to_following"] = rounded(strength_ratio, 6)

    return {
        "band_names": names,
        "candidate_count_before_merge": len(candidates),
        "detection_params_effective": {
            "adaptive_window_seconds": rounded(params["adaptive_window_seconds"], 6),
            "peak_min_distance_ms": rounded(params["peak_min_distance_ms"], 6),
            "peak_prominence_ratio": rounded(params["peak_prominence_ratio"], 6),
            "stft_hop": int(params["stft_hop"]),
            "stft_window": int(params["stft_window"]),
            "tail_suppression_ms": rounded(params["tail_suppression_ms"], 6),
            "threshold_floor_ratio": rounded(params["threshold_floor_ratio"], 6),
            "threshold_mad_multiplier": rounded(params["threshold_mad_multiplier"], 6),
        },
        "envelope": {
            "frame_times_samples": [int(value) for value in stft["frame_times_samples"]],
            "strength": [rounded(value, 9) for value in strength.tolist()],
            "threshold": [rounded(value, 9) for value in threshold.tolist()],
        },
        "events": events,
        "frame_count": int(stft["frame_count"]),
        "sample_rate": int(sample_rate),
        "stft_hop": int(stft["hop"]),
        "stft_window": int(stft["window_size"]),
        "suppressed_merged_candidates": int(len(candidates) - len(events)),
    }

