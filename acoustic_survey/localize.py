from __future__ import annotations

from typing import Any

import numpy as np

from .loader import SurveyData
from .utils import next_power_of_two, parabolic_peak


def build_adjacency(survey: SurveyData, config: dict[str, Any]) -> list[dict[str, Any]]:
    k_nearest = int(config.get("localization", {}).get("adjacent_k", 2))
    station_ids = sorted(survey.stations)
    edges: set[tuple[str, str]] = set()
    for station_id in station_ids:
        origin = survey.stations[station_id]
        distances: list[tuple[float, str]] = []
        for other_id in station_ids:
            if other_id == station_id:
                continue
            other = survey.stations[other_id]
            distance = float(np.hypot(origin.x_m - other.x_m, origin.y_m - other.y_m))
            distances.append((distance, other_id))
        distances.sort(key=lambda item: (item[0], item[1]))
        for distance, other_id in distances[: max(1, k_nearest)]:
            edges.add(tuple(sorted((station_id, other_id))))
    return [
        {"station_a": left, "station_b": right, "distance_m": float(np.hypot(survey.stations[left].x_m - survey.stations[right].x_m, survey.stations[left].y_m - survey.stations[right].y_m))}
        for left, right in sorted(edges)
    ]


def extract_equal_window(audio: np.ndarray, sample_rate: int, center_s: float, window_s: float) -> np.ndarray:
    window_samples = max(64, int(round(window_s * sample_rate)))
    center_sample = int(round(center_s * sample_rate))
    start_sample = center_sample - window_samples // 2
    output = np.zeros(window_samples, dtype=np.float64)
    source_start = max(0, start_sample)
    source_end = min(len(audio), start_sample + window_samples)
    destination_start = source_start - start_sample
    destination_end = destination_start + (source_end - source_start)
    if source_end > source_start:
        output[destination_start:destination_end] = audio[source_start:source_end]
    return output


def segment_snr_db(audio: np.ndarray, sample_rate: int, start_s: float, end_s: float) -> float:
    event_start = max(0, int(round(start_s * sample_rate)))
    event_end = min(len(audio), int(round(end_s * sample_rate)))
    event = audio[event_start:event_end]
    noise_end = max(0, event_start - int(round(0.08 * sample_rate)))
    noise_start = max(0, noise_end - int(round(0.55 * sample_rate)))
    noise = audio[noise_start:noise_end]
    if len(noise) < int(0.05 * sample_rate):
        noise = audio[: min(len(audio), int(0.2 * sample_rate))]
    event_rms = float(np.sqrt(np.mean(event**2) + 1e-12)) if len(event) else 1e-6
    noise_rms = float(np.sqrt(np.mean(noise**2) + 1e-12)) if len(noise) else 1e-6
    return float(20.0 * np.log10(event_rms / noise_rms + 1e-12))


def frame_envelope_periodicity_score(
    audio: np.ndarray,
    sample_rate: int,
    center_s: float,
    window_s: float,
    period_s: float,
) -> float:
    """Normalized frame-RMS autocorrelation at the diagnosed beat period."""
    window = extract_equal_window(audio, sample_rate, center_s, window_s)
    frame_length = max(64, int(round(0.02 * sample_rate)))
    hop_length = max(16, int(round(0.01 * sample_rate)))
    rms_values: list[float] = []
    for start in range(0, max(1, len(window) - frame_length + 1), hop_length):
        frame = window[start : start + frame_length]
        if len(frame) < frame_length * 0.5:
            break
        rms_values.append(float(np.sqrt(np.mean(frame**2) + 1e-12)))
    envelope = np.asarray(rms_values, dtype=float)
    if len(envelope) < 12:
        return 0.0
    envelope = envelope - float(np.mean(envelope))
    norm = float(np.dot(envelope, envelope))
    if norm <= 1e-12:
        return 0.0
    correlation = np.correlate(envelope, envelope, mode="full")[len(envelope) - 1 :] / norm
    lag_frames = int(round(period_s / (hop_length / float(sample_rate))))
    if lag_frames <= 0 or lag_frames >= len(correlation):
        return 0.0
    return float(np.clip(correlation[lag_frames], -1.0, 1.0))


def gcc_phat_pair(
    audio_a: np.ndarray,
    audio_b: np.ndarray,
    sample_rate: int,
    max_lag_s: float,
    ambiguity_search_s: float = 0.9,
) -> dict[str, Any]:
    x = np.asarray(audio_a, dtype=np.float64)
    y = np.asarray(audio_b, dtype=np.float64)
    x = x - np.mean(x)
    y = y - np.mean(y)
    fft_size = next_power_of_two(2 * max(len(x), len(y)) - 1)
    spectrum_x = np.fft.rfft(x, n=fft_size)
    spectrum_y = np.fft.rfft(y, n=fft_size)
    cross = spectrum_x * np.conj(spectrum_y)
    gcc = np.fft.irfft(cross / (np.abs(cross) + 1e-10), n=fft_size)
    gcc_shifted = np.fft.fftshift(gcc)
    lags_s = (np.arange(-fft_size // 2, fft_size // 2) / float(sample_rate))

    physical_mask = np.abs(lags_s) <= max_lag_s
    physical_indices = np.flatnonzero(physical_mask)
    if len(physical_indices) == 0:
        return {"lag_s": None, "tdoa_b_minus_a_s": None, "error": "empty_lag_range"}
    peak_local = int(np.argmax(gcc_shifted[physical_indices]))
    peak_index = int(physical_indices[peak_local])
    offset, peak_value = parabolic_peak(gcc_shifted, peak_index)
    refined_index = peak_index + offset
    lag_s = float(refined_index - fft_size // 2) / float(sample_rate)
    tdoa_b_minus_a = -lag_s

    search_mask = np.abs(lags_s) <= max(ambiguity_search_s, max_lag_s * 2.0)
    search_indices = np.flatnonzero(search_mask)
    search_values = gcc_shifted[search_indices]
    median_value = float(np.median(search_values))
    std_value = float(np.std(search_values) + 1e-12)
    prominence_z = float((float(peak_value) - median_value) / std_value)

    local_maxima: list[int] = []
    for relative_index in range(1, len(search_indices) - 1):
        absolute_index = int(search_indices[relative_index])
        if gcc_shifted[absolute_index] >= gcc_shifted[absolute_index - 1] and gcc_shifted[absolute_index] > gcc_shifted[absolute_index + 1]:
            if abs(absolute_index - refined_index) > max(4.0, 0.006 * sample_rate):
                local_maxima.append(absolute_index)
    second_index = max(local_maxima, key=lambda index: float(gcc_shifted[index]), default=None)
    second_lag_s = None
    second_peak = 0.0
    second_ratio = 0.0
    alias_gap_s = None
    if second_index is not None:
        second_offset, second_value = parabolic_peak(gcc_shifted, second_index)
        second_refined = second_index + second_offset
        second_lag_s = float(second_refined - fft_size // 2) / float(sample_rate)
        second_peak = float(second_value)
        second_ratio = float(peak_value / (abs(second_peak) + 1e-12))
        alias_gap_s = abs(second_lag_s - lag_s)

    return {
        "lag_s": round(lag_s, 6),
        "tdoa_b_minus_a_s": round(tdoa_b_minus_a, 6),
        "gcc_peak": round(float(peak_value), 6),
        "gcc_prominence_z": round(prominence_z, 3),
        "second_lag_s": round(second_lag_s, 6) if second_lag_s is not None else None,
        "second_peak": round(second_peak, 6),
        "peak_to_second_ratio": round(second_ratio, 4),
        "alias_gap_s": round(alias_gap_s, 6) if alias_gap_s is not None else None,
        "max_lag_search_s": round(float(max_lag_s), 6),
    }


def _azimuth_from_point(point: np.ndarray, reference: tuple[float, float]) -> tuple[float, float]:
    dx = float(point[0] - reference[0])
    dy = float(point[1] - reference[1])
    compass = float((np.degrees(np.arctan2(dx, dy)) + 360.0) % 360.0)
    mathematical = float((np.degrees(np.arctan2(dy, dx)) + 360.0) % 360.0)
    return compass, mathematical


def solve_source_position(
    measurements: list[dict[str, Any]],
    survey: SurveyData,
    config: dict[str, Any],
) -> dict[str, Any]:
    usable = [item for item in measurements if item.get("tdoa_b_minus_a_s") is not None]
    if len(usable) < 2:
        return {"source_x_m": None, "source_y_m": None, "azimuth_deg": None, "azimuth_math_deg": None, "residual_rms_s": None, "iterations": 0}
    speed = float(config.get("sound_speed_m_s", 343.0))
    coords = {sid: np.asarray([station.x_m, station.y_m], dtype=float) for sid, station in survey.stations.items()}

    rows: list[tuple[np.ndarray, np.ndarray, float, float]] = []
    for item in usable:
        point_a = coords[item["station_a"]]
        point_b = coords[item["station_b"]]
        tau = float(item["tdoa_b_minus_a_s"]) * speed
        weight = float(item.get("solve_weight", 1.0))
        rows.append((point_a, point_b, tau, weight))

    all_x = np.concatenate([pair[0][0:1] for pair in rows] + [pair[1][0:1] for pair in rows])
    all_y = np.concatenate([pair[0][1:2] for pair in rows] + [pair[1][1:2] for pair in rows])
    x_grid = np.arange(float(all_x.min()) - 60.0, float(all_x.max()) + 60.0 + 1e-9, 1.0)
    y_grid = np.arange(float(all_y.min()) - 60.0, float(all_y.max()) + 60.0 + 1e-9, 1.0)
    grid_x, grid_y = np.meshgrid(x_grid, y_grid)
    candidates = np.column_stack([grid_x.ravel(), grid_y.ravel()])
    objective = np.zeros(len(candidates), dtype=float)
    for point_a, point_b, tau_m, weight in rows:
        dist_a = np.linalg.norm(candidates - point_a[None, :], axis=1)
        dist_b = np.linalg.norm(candidates - point_b[None, :], axis=1)
        predicted = dist_b - dist_a
        objective += weight * (predicted - tau_m) ** 2
    best = int(np.argmin(objective))
    point = candidates[best].copy()

    for iteration in range(25):
        residuals = []
        jacobian = []
        for point_a, point_b, tau_m, weight in rows:
            vec_a = point - point_a
            vec_b = point - point_b
            dist_a = max(float(np.linalg.norm(vec_a)), 1e-6)
            dist_b = max(float(np.linalg.norm(vec_b)), 1e-6)
            predicted_m = dist_b - dist_a
            residuals.append(weight * (predicted_m - tau_m))
            jacobian.append(weight * (vec_b / dist_b - vec_a / dist_a))
        residual_array = np.asarray(residuals)
        jacobian_array = np.asarray(jacobian)
        delta, *_ = np.linalg.lstsq(jacobian_array, -residual_array, rcond=None)
        point = point + delta
        if float(np.linalg.norm(delta)) < 1e-5:
            break

    residual_squared = []
    for point_a, point_b, tau_m, weight in rows:
        predicted_tau_s = float(np.linalg.norm(point - point_b) - np.linalg.norm(point - point_a)) / speed
        observed_tau_s = tau_m / speed
        residual_squared.append((predicted_tau_s - observed_tau_s) ** 2)
    residual_rms = float(np.sqrt(np.mean(residual_squared)))
    ref = (
        float(config.get("localization", {}).get("azimuth_reference_x_m", 0.0)),
        float(config.get("localization", {}).get("azimuth_reference_y_m", 0.0)),
    )
    azimuth, math_azimuth = _azimuth_from_point(point, ref)
    return {
        "source_x_m": round(float(point[0]), 3),
        "source_y_m": round(float(point[1]), 3),
        "azimuth_deg": round(azimuth, 3),
        "azimuth_math_deg": round(math_azimuth, 3),
        "azimuth_reference_x_m": ref[0],
        "azimuth_reference_y_m": ref[1],
        "residual_rms_s": round(residual_rms, 6),
        "residual_rms_m": round(residual_rms * speed, 3),
        "iterations": iteration + 1,
    }


def localize_event(
    event: dict[str, Any],
    waveforms: dict[str, np.ndarray],
    survey: SurveyData,
    grid: dict[str, Any],
    adjacency: list[dict[str, Any]],
    config: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    loc_cfg = config.get("localization", {})
    speed = float(config.get("sound_speed_m_s", 343.0))
    beat_period = float(grid["shared_beat_period_s"])
    member_intervals = {row["station_id"]: row for row in event.get("station_intervals", [])}
    global_duration = float(event["duration_s"])
    window_s = float(
        np.clip(
            global_duration + 0.7,
            float(loc_cfg.get("min_window_s", 1.5)),
            float(loc_cfg.get("max_window_s", 3.8)),
        )
    )
    member_centers = [
        0.5 * (float(row["station_start_s"]) + float(row["station_end_s"]))
        for row in event.get("station_intervals", [])
    ]
    common_center_s = float(np.median(member_centers)) if member_centers else float(event["start_s"])
    station_snr: dict[str, float] = {}
    for station_id, row in member_intervals.items():
        if station_id in waveforms:
            station_snr[station_id] = segment_snr_db(
                waveforms[station_id],
                survey.recordings[station_id].sample_rate,
                float(row["station_start_s"]),
                float(row["station_end_s"]),
            )
    median_station_snr = float(np.median(list(station_snr.values()))) if station_snr else None
    periodicity_scores = [
        frame_envelope_periodicity_score(
            waveforms[station_id],
            survey.recordings[station_id].sample_rate,
            common_center_s,
            window_s,
            beat_period,
        )
        for station_id in member_intervals
        if station_id in waveforms
    ]
    event_periodicity = float(np.median(periodicity_scores)) if periodicity_scores else 0.0

    pair_rows: list[dict[str, Any]] = []
    for edge in adjacency:
        station_a = edge["station_a"]
        station_b = edge["station_b"]
        if station_a not in member_intervals or station_b not in member_intervals:
            continue
        if station_a not in waveforms or station_b not in waveforms:
            continue
        row_a = member_intervals[station_a]
        row_b = member_intervals[station_b]
        audio_a = extract_equal_window(waveforms[station_a], survey.recordings[station_a].sample_rate, common_center_s, window_s)
        audio_b = extract_equal_window(waveforms[station_b], survey.recordings[station_b].sample_rate, common_center_s, window_s)
        max_lag = edge["distance_m"] / speed * float(loc_cfg.get("lag_search_factor", 1.25))
        measurement = gcc_phat_pair(audio_a, audio_b, survey.recordings[station_a].sample_rate, max_lag)
        snr_a = station_snr.get(station_a, segment_snr_db(waveforms[station_a], survey.recordings[station_a].sample_rate, float(row_a["station_start_s"]), float(row_a["station_end_s"])))
        snr_b = station_snr.get(station_b, segment_snr_db(waveforms[station_b], survey.recordings[station_b].sample_rate, float(row_b["station_start_s"]), float(row_b["station_end_s"])))
        snr_min = min(snr_a, snr_b)
        snr_mean = 0.5 * (snr_a + snr_b)

        low_snr = snr_min < float(loc_cfg.get("snr_reliable_db", 10.0))
        weak_gcc = measurement.get("gcc_prominence_z", 0.0) < float(loc_cfg.get("gcc_prominence_reliable", 5.0))
        low_ratio = measurement.get("peak_to_second_ratio", 0.0) < float(loc_cfg.get("peak_ratio_reliable", 1.65))
        alias_gap = measurement.get("alias_gap_s")
        periodic_ambiguity = bool(
            alias_gap is not None
            and abs(float(alias_gap) - beat_period) <= 0.2 * beat_period
            and measurement.get("peak_to_second_ratio", 999) < 1.0 / float(loc_cfg.get("ambiguity_peak_ratio", 0.78))
        )
        reliable = (
            not weak_gcc
            and not low_ratio
            and not periodic_ambiguity
            and measurement.get("tdoa_b_minus_a_s") is not None
        )
        measurement.update(
            {
                "event_id": event["event_id"],
                "station_a": station_a,
                "station_b": station_b,
                "distance_m": round(edge["distance_m"], 3),
                "snr_a_db": round(snr_a, 3),
                "snr_b_db": round(snr_b, 3),
                "snr_min_db": round(snr_min, 3),
                "snr_mean_db": round(snr_mean, 3),
                "low_snr": bool(low_snr),
                "weak_gcc": bool(weak_gcc),
                "low_peak_ratio": bool(low_ratio),
                "periodic_ambiguity": bool(periodic_ambiguity),
                "pair_reliable": bool(reliable),
                "solve_weight": 1.0 if reliable else float(np.clip(measurement.get("peak_to_second_ratio", 1.0), 0.2, 3.0)),
            }
        )
        pair_rows.append(measurement)

    reliable_measurements = [row for row in pair_rows if row["pair_reliable"]]
    solve_measurements = reliable_measurements if len(reliable_measurements) >= 2 else pair_rows
    localization = solve_source_position(solve_measurements, survey, config)
    residual_ok = localization.get("residual_rms_s") is not None and localization["residual_rms_s"] <= float(loc_cfg.get("localization_residual_reliable_s", 0.075))
    event_snr_threshold = float(loc_cfg.get("event_snr_reliable_db", 8.0))
    low_snr_event = median_station_snr is not None and median_station_snr < event_snr_threshold
    periodic_strength_threshold = float(loc_cfg.get("periodic_event_strength", 0.5))
    strong_periodic_event = event_periodicity >= periodic_strength_threshold
    ambiguous_event = any(row["periodic_ambiguity"] for row in pair_rows) or strong_periodic_event
    reasons: list[str] = []
    if len(reliable_measurements) < 3:
        reasons.append(f"可靠TDOA配对不足({len(reliable_measurements)}/{len(pair_rows)})")
    if low_snr_event:
        reasons.append("低信噪比")
    if ambiguous_event:
        reasons.append("周期声导致时延峰模糊")
    if not residual_ok:
        reasons.append("TDOA定位残差过大")
    if localization.get("azimuth_deg") is None:
        reasons.append("无法解算声源坐标")
    azimuth_reliable = not reasons and len(reliable_measurements) >= 3 and residual_ok

    localization.update(
        {
            "event_id": event["event_id"],
            "n_pair_measurements": len(pair_rows),
            "n_reliable_pairs": len(reliable_measurements),
            "snr_min_db": round(min((row["snr_min_db"] for row in pair_rows), default=None), 3) if pair_rows else None,
            "snr_mean_db": round(float(np.mean([row["snr_mean_db"] for row in pair_rows])), 3) if pair_rows else None,
            "median_station_snr_db": round(median_station_snr, 3) if median_station_snr is not None else None,
            "low_snr": bool(low_snr_event),
            "periodic_ambiguity": bool(ambiguous_event),
            "event_periodicity_score": round(event_periodicity, 4),
            "azimuth_reliable": bool(azimuth_reliable),
            "reliability_reasons": reasons,
            "pair_measurements": pair_rows,
        }
    )
    event["localization"] = localization
    timeline_row = {
        "event_id": event["event_id"],
        "azimuth_deg": localization.get("azimuth_deg"),
        "azimuth_math_deg": localization.get("azimuth_math_deg"),
        "source_x_m": localization.get("source_x_m"),
        "source_y_m": localization.get("source_y_m"),
        "azimuth_reliable": azimuth_reliable,
        "localization_residual_s": localization.get("residual_rms_s"),
        "n_reliable_pairs": len(reliable_measurements),
        "snr_min_db": localization.get("snr_min_db"),
        "periodic_ambiguity": ambiguous_event,
        "reliability_reasons": ";".join(reasons),
    }
    return timeline_row, pair_rows
