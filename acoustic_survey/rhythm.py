from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .classify import SwitchCandidate
from .features import FrameFeatures, smoothed_rhythm_signal
from .utils import circular_median_phase, moving_average, parabolic_peak, wrap_phase


@dataclass
class StationRhythm:
    station_id: str
    features: FrameFeatures
    stable_indices: np.ndarray
    switches: list[SwitchCandidate]
    marker_times: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ratio_peaks_s: np.ndarray = field(default_factory=lambda: np.zeros(0))
    event_onset_times: np.ndarray = field(default_factory=lambda: np.zeros(0))


def detect_peaks(
    signal: np.ndarray,
    dt_s: float,
    min_distance_s: float = 0.42,
    height_sigma: float = 0.55,
) -> np.ndarray:
    values = np.asarray(signal, dtype=float)
    if len(values) < 3:
        return np.zeros(0, dtype=int)
    is_local_max = (values[1:-1] > values[:-2]) & (values[1:-1] >= values[2:])
    candidates = np.flatnonzero(is_local_max) + 1
    threshold = float(np.mean(values) + height_sigma * np.std(values))
    candidates = candidates[values[candidates] >= threshold]
    min_distance_samples = max(1, int(round(min_distance_s / max(dt_s, 1e-6))))
    ordered = sorted(candidates, key=lambda index: float(values[index]), reverse=True)
    selected: list[int] = []
    for index in ordered:
        if all(abs(index - other) >= min_distance_samples for other in selected):
            selected.append(int(index))
    return np.asarray(sorted(selected), dtype=int)


def autocorrelation_curve(signal: np.ndarray) -> np.ndarray:
    values = np.asarray(signal, dtype=float)
    centered = values - np.mean(values)
    norm = float(np.dot(centered, centered))
    if norm <= 1e-12:
        return np.zeros(len(values), dtype=float)
    correlation = np.correlate(centered, centered, mode="full")[len(values) - 1 :]
    return correlation / norm


def autocorr_strength_at(curve: np.ndarray, lag_s: float, dt_s: float) -> float:
    lag = int(round(lag_s / max(dt_s, 1e-6)))
    if lag <= 0 or lag >= len(curve):
        return 0.0
    offset, refined = parabolic_peak(curve, lag)
    return float(np.clip(refined, -1.0, 1.0))


def cluster_intervals(values: np.ndarray, tolerance_fraction: float = 0.08) -> list[dict[str, Any]]:
    ordered = sorted(float(value) for value in values if np.isfinite(value) and value > 0)
    clusters: list[dict[str, Any]] = []
    for value in ordered:
        if not clusters:
            clusters.append({"center": value, "count": 1, "sum": value, "members": [value]})
            continue
        cluster = clusters[-1]
        tolerance = max(0.035, tolerance_fraction * cluster["center"])
        if abs(value - cluster["center"]) <= tolerance:
            cluster["members"].append(value)
            cluster["count"] += 1
            cluster["sum"] += value
            cluster["center"] = cluster["sum"] / cluster["count"]
        else:
            clusters.append({"center": value, "count": 1, "sum": value, "members": [value]})
    return [
        {
            "period_s": round(cluster["center"], 6),
            "count": int(cluster["count"]),
            "median_s": round(float(np.median(cluster["members"])), 6),
            "mad_s": round(float(np.median(np.abs(np.asarray(cluster["members"]) - np.median(cluster["members"])))), 6),
        }
        for cluster in clusters
    ]


def phase_consistency(times: np.ndarray, period_s: float) -> dict[str, Any]:
    times = np.asarray(times, dtype=float)
    if len(times) < 2 or period_s <= 0:
        return {"concentration": 0.0, "rms_residual_s": None, "median_abs_residual_s": None, "phase_s": None, "n": int(len(times))}
    phase = circular_median_phase(times, period_s)
    residuals = wrap_phase(times - phase, period_s)
    angles = 2.0 * np.pi * (times % period_s) / period_s
    concentration = float(np.abs(np.mean(np.exp(1j * angles))))
    return {
        "concentration": round(concentration, 6),
        "rms_residual_s": round(float(np.sqrt(np.mean(residuals**2))), 6),
        "median_abs_residual_s": round(float(np.median(np.abs(residuals))), 6),
        "phase_s": round(phase, 6),
        "n": int(len(times)),
    }


def segment_phase_consistency(times: np.ndarray, period_s: float, split_gap_s: float) -> tuple[float, list[dict[str, Any]]]:
    ordered = np.sort(np.asarray(times, dtype=float))
    if len(ordered) == 0:
        return 0.0, []
    breaks = np.flatnonzero(np.diff(ordered) > split_gap_s) + 1
    segments = np.split(ordered, breaks)
    details: list[dict[str, Any]] = []
    weighted_sum = 0.0
    weight_sum = 0
    for segment_index, segment in enumerate(segments):
        if len(segment) < 3:
            metrics = phase_consistency(segment, period_s)
            metrics["segment_index"] = segment_index
            metrics["start_s"] = round(float(segment[0]), 6)
            metrics["end_s"] = round(float(segment[-1]), 6)
            details.append(metrics)
            continue
        metrics = phase_consistency(segment, period_s)
        metrics["segment_index"] = segment_index
        metrics["start_s"] = round(float(segment[0]), 6)
        metrics["end_s"] = round(float(segment[-1]), 6)
        details.append(metrics)
        weighted_sum += metrics["concentration"] * len(segment)
        weight_sum += len(segment)
    return (weighted_sum / weight_sum if weight_sum else 0.0), details


def build_station_rhythm(
    station_id: str,
    features: FrameFeatures,
    stable_indices: np.ndarray,
    switches: list[SwitchCandidate],
    event_onset_times: np.ndarray | None = None,
) -> StationRhythm:
    dt_s = features.hop_length / float(features.sample_rate)
    ratio_signal = smoothed_rhythm_signal(features)
    energy_smooth = moving_average(features.rms_db, 5)
    energy_trend = moving_average(energy_smooth, 31)
    energy_signal = energy_smooth - energy_trend

    def _zscore(values: np.ndarray) -> np.ndarray:
        scale = float(np.std(values) + 1e-9)
        return (values - np.mean(values)) / scale

    rhythm_signal = 0.68 * _zscore(ratio_signal) + 0.32 * _zscore(energy_signal)
    peak_indices = detect_peaks(rhythm_signal, dt_s, min_distance_s=0.34, height_sigma=0.45)
    ratio_peaks = features.times_s[peak_indices]
    switch_times = np.asarray([switch.time_s for switch in switches], dtype=float)
    onset_times = np.asarray(
        np.zeros(0) if event_onset_times is None else event_onset_times,
        dtype=float,
    )
    parts = [array for array in (switch_times, ratio_peaks, onset_times) if len(array)]
    combined = np.concatenate(parts) if parts else np.zeros(0)
    combined = np.sort(combined)
    deduped: list[float] = []
    for value in combined:
        if not deduped or abs(value - deduped[-1]) > 0.09:
            deduped.append(float(value))
    return StationRhythm(
        station_id=station_id,
        features=features,
        stable_indices=stable_indices,
        switches=switches,
        marker_times=np.asarray(deduped, dtype=float),
        ratio_peaks_s=ratio_peaks,
        event_onset_times=onset_times,
    )


def _interval_histogram(intervals: np.ndarray, max_s: float = 3.2, bin_width_s: float = 0.05) -> list[dict[str, Any]]:
    edges = np.arange(0.0, max_s + bin_width_s / 2, bin_width_s)
    counts, _ = np.histogram(intervals[(intervals > 0) & (intervals <= max_s)], bins=edges)
    return [
        {
            "bin_start_s": round(float(edges[index]), 3),
            "bin_end_s": round(float(edges[index + 1]), 3),
            "count": int(counts[index]),
        }
        for index in range(len(counts))
        if counts[index] > 0
    ]


def meter_constrained_candidate(
    station_rhythms: list[StationRhythm],
    event_interval_array: np.ndarray,
    config: dict[str, Any],
    dt_s: float,
    average_curve: np.ndarray,
) -> dict[str, Any] | None:
    rhythm_cfg = config["rhythm"]
    beat_min, beat_max = (float(value) for value in rhythm_cfg["beat_period_range_s"])
    beats_per_bar = int(rhythm_cfg.get("beats_per_bar", 4))
    clusters = cluster_intervals(event_interval_array, tolerance_fraction=0.06)
    valid: list[tuple[int, dict[str, Any], float]] = []
    for cluster in clusters:
        bar_period = float(cluster["median_s"])
        beat_period = bar_period / beats_per_bar
        if (
            int(cluster["count"]) >= 8
            and beat_min <= beat_period <= beat_max
            and beat_min * beats_per_bar * 0.85 <= bar_period <= beat_max * beats_per_bar * 1.15
        ):
            valid.append((int(cluster["count"]), cluster, beat_period))
    if not valid:
        return None

    support_count, cluster, beat_period = max(valid, key=lambda item: item[0])
    bar_period = float(cluster["median_s"])
    station_phase: list[dict[str, Any]] = []
    phase_scores: list[float] = []
    residual_rms: list[float] = []
    segment_details: list[dict[str, Any]] = []
    for station in station_rhythms:
        phase_times = station.event_onset_times if len(station.event_onset_times) >= 3 else station.marker_times
        metrics = phase_consistency(phase_times, beat_period)
        station_phase.append({"station_id": station.station_id, **metrics})
        phase_scores.append(float(metrics["concentration"]))
        if metrics["rms_residual_s"] is not None:
            residual_rms.append(float(metrics["rms_residual_s"]))
        _, details = segment_phase_consistency(
            station.marker_times,
            beat_period,
            split_gap_s=max(1.15, 1.6 * beat_period),
        )
        segment_details.append({"station_id": station.station_id, "segments": details})

    interval_support = 0.0
    if len(event_interval_array):
        aligned = 0
        for interval in event_interval_array:
            multiples = np.arange(1, beats_per_bar * 3 + 1) * beat_period
            relative_error = np.min(np.abs(interval - multiples) / multiples)
            if relative_error <= 0.12:
                aligned += 1
        interval_support = aligned / len(event_interval_array)

    phase_mean = float(np.mean(phase_scores)) if phase_scores else 0.0
    phase_min = float(np.min(phase_scores)) if phase_scores else 0.0
    residual_mean = float(np.mean(residual_rms)) if residual_rms else 9.99
    ac_strength = autocorr_strength_at(average_curve, beat_period, dt_s) if len(average_curve) > 1 else 0.0
    score = float(
        0.46 * phase_mean
        + 0.30 * interval_support
        + 0.12 * max(0.0, ac_strength)
        + 0.12 * min(1.0, support_count / 80.0)
    )
    return {
        "candidate_id": "METER-SELECTED",
        "rank": 1,
        "cycle_period_s": round(bar_period, 6),
        "cycle_relation": f"dominant bar recurrence / {beats_per_bar} beats",
        "cycle_beats": beats_per_bar,
        "beat_period_s": round(beat_period, 6),
        "phase_consistency_mean": round(phase_mean, 6),
        "phase_consistency_min": round(phase_min, 6),
        "phase_residual_rms_s": round(residual_mean, 6),
        "interval_alignment_support": round(interval_support, 6),
        "autocorrelation_strength": round(ac_strength, 6),
        "cycle_support_count": support_count,
        "marker_count": int(sum(len(station.event_onset_times) for station in station_rhythms)),
        "source": "meter_constrained_event_interval",
        "score": round(score, 6),
        "selected": True,
        "meter_constrained": True,
        "station_phase": station_phase,
        "segments": segment_details,
    }


def diagnose_rhythm(station_rhythms: list[StationRhythm], config: dict[str, Any]) -> dict[str, Any]:
    rhythm_cfg = config["rhythm"]
    beat_min, beat_max = [float(value) for value in rhythm_cfg["beat_period_range_s"]]
    cycle_min, cycle_max = [float(value) for value in rhythm_cfg["cycle_period_range_s"]]
    beats_per_bar = int(rhythm_cfg.get("beats_per_bar", 4))
    candidate_limit = int(rhythm_cfg.get("candidate_limit", 12))

    all_marker_intervals: list[float] = []
    all_switch_intervals: list[float] = []
    all_event_onset_intervals: list[float] = []
    average_curves: list[np.ndarray] = []
    dt_values: set[float] = set()

    for station in station_rhythms:
        dt_s = station.features.hop_length / float(station.features.sample_rate)
        dt_values.add(round(dt_s, 9))
        if len(station.marker_times) >= 2:
            marker_intervals = np.diff(station.marker_times)
            all_marker_intervals.extend(marker_intervals[(marker_intervals >= 0.2) & (marker_intervals <= cycle_max)])
        switch_times = np.asarray([item.time_s for item in station.switches], dtype=float)
        if len(switch_times) >= 2:
            switch_intervals = np.diff(switch_times)
            all_switch_intervals.extend(switch_intervals[(switch_intervals >= 0.2) & (switch_intervals <= cycle_max)])
        onset_times = np.sort(np.asarray(station.event_onset_times, dtype=float))
        if len(onset_times) >= 2:
            onset_intervals = np.diff(onset_times)
            all_event_onset_intervals.extend(onset_intervals[(onset_intervals >= 0.2) & (onset_intervals <= cycle_max)])
        curve = autocorrelation_curve(smoothed_rhythm_signal(station.features))
        average_curves.append(curve)

    dt_s = float(next(iter(dt_values), 0.02))
    pooled_intervals = np.asarray(all_marker_intervals + all_switch_intervals, dtype=float)
    marker_interval_array = np.asarray(all_marker_intervals, dtype=float)
    switch_interval_array = np.asarray(all_switch_intervals, dtype=float)
    event_onset_interval_array = np.asarray(all_event_onset_intervals, dtype=float)
    cycle_interval_array = np.asarray(all_event_onset_intervals + all_switch_intervals, dtype=float)

    cycle_candidates: dict[float, dict[str, Any]] = {}
    for cluster in cluster_intervals(event_onset_interval_array, tolerance_fraction=0.06):
        period = float(cluster["period_s"])
        if cycle_min <= period <= cycle_max:
            cycle_candidates[round(period, 4)] = {"period_s": period, "source": "event_onset_cluster", "support": cluster["count"]}
    for cluster in cluster_intervals(cycle_interval_array, tolerance_fraction=0.075):
        period = float(cluster["period_s"])
        if cycle_min <= period <= cycle_max:
            key = round(period, 4)
            existing = cycle_candidates.get(key)
            if existing is None or cluster["count"] > int(existing.get("support", 0)):
                cycle_candidates[key] = {"period_s": period, "source": "onset_switch_cluster", "support": cluster["count"]}

    if average_curves:
        min_length = min(len(curve) for curve in average_curves)
        average_curve = np.mean(np.asarray([curve[:min_length] for curve in average_curves]), axis=0)
        lag_min = max(2, int(round(cycle_min / dt_s)))
        lag_max = min(len(average_curve) - 2, int(round(cycle_max / dt_s)))
        if lag_max > lag_min:
            local = detect_peaks(average_curve[lag_min:lag_max], dt_s, min_distance_s=0.12, height_sigma=-0.2)
            for peak_index in local:
                lag_index = lag_min + int(peak_index)
                offset, strength = parabolic_peak(average_curve, lag_index)
                period = float((lag_index + offset) * dt_s)
                if cycle_min <= period <= cycle_max and strength > float(rhythm_cfg.get("autocorr_min_strength", 0.18)):
                    key = round(period, 4)
                    existing = cycle_candidates.get(key)
                    if existing is None or strength > existing.get("autocorr_strength", 0.0):
                        cycle_candidates[key] = {
                            "period_s": period,
                            "source": "autocorrelation",
                            "support": len(station_rhythms),
                            "autocorr_strength": float(strength),
                        }
    else:
        average_curve = np.zeros(1)

    # Always include a coarse grid around strong interval clusters and one-bar/half relations.
    base_periods = [item["period_s"] for item in cycle_candidates.values()]
    for base in list(base_periods)[:12]:
        for multiplier in (0.5, 1.0, 2.0, 4.0):
            period = base * multiplier
            if cycle_min <= period <= cycle_max:
                cycle_candidates.setdefault(round(period, 4), {"period_s": period, "source": "ratio_expansion", "support": 0})

    candidate_rows: list[dict[str, Any]] = []
    seen_beat: dict[float, dict[str, Any]] = {}
    for cycle_info in cycle_candidates.values():
        cycle_period = float(cycle_info["period_s"])
        for cycle_beats in range(1, beats_per_bar * 2 + 1):
            beat_period = cycle_period / cycle_beats
            if not (beat_min <= beat_period <= beat_max):
                continue
            key = round(beat_period, 4)
            phase_scores: list[float] = []
            residual_rms: list[float] = []
            segment_details_all: list[list[dict[str, Any]]] = []
            marker_counts = 0
            for station in station_rhythms:
                phase_times = (
                    station.event_onset_times
                    if len(station.event_onset_times) >= 3
                    else station.marker_times
                )
                consistency, details = segment_phase_consistency(
                    phase_times, beat_period, split_gap_s=max(1.15, 1.6 * beat_period)
                )
                phase_scores.append(consistency)
                marker_counts += int(len(station.marker_times))
                station_metrics = phase_consistency(phase_times, beat_period)
                if station_metrics["rms_residual_s"] is not None:
                    residual_rms.append(float(station_metrics["rms_residual_s"]))
                segment_details_all.append(details)

            phase_mean = float(np.mean(phase_scores)) if phase_scores else 0.0
            phase_min = float(np.min(phase_scores)) if phase_scores else 0.0
            residual_mean = float(np.mean(residual_rms)) if residual_rms else 9.99
            interval_support = 0.0
            if len(cycle_interval_array):
                aligned = 0
                for interval in cycle_interval_array:
                    multiples = np.arange(1, 9) * beat_period
                    relative_error = np.min(np.abs(interval - multiples) / multiples)
                    if relative_error <= 0.14:
                        aligned += 1
                interval_support = aligned / len(cycle_interval_array)

            ac_strength = autocorr_strength_at(average_curve, cycle_period, dt_s) if len(average_curve) > 1 else 0.0
            row = {
                "candidate_id": f"C{len(candidate_rows) + 1:02d}",
                "cycle_period_s": round(cycle_period, 6),
                "cycle_relation": f"cycle={cycle_beats} beat(s)",
                "cycle_beats": cycle_beats,
                "beat_period_s": round(beat_period, 6),
                "phase_consistency_mean": round(phase_mean, 6),
                "phase_consistency_min": round(phase_min, 6),
                "phase_residual_rms_s": round(residual_mean, 6),
                "interval_alignment_support": round(interval_support, 6),
                "autocorrelation_strength": round(ac_strength, 6),
                "cycle_support_count": int(cycle_info.get("support", 0)),
                "marker_count": marker_counts,
                "source": cycle_info.get("source", "unknown"),
                "score": 0.0,
                "selected": False,
                "station_phase": [
                    {
                        "station_id": station.station_id,
                        **phase_consistency(
                            station.event_onset_times
                            if len(station.event_onset_times) >= 3
                            else station.marker_times,
                            beat_period,
                        ),
                    }
                    for station in station_rhythms
                ],
                "segments": [
                    {"station_id": station.station_id, "segments": details}
                    for station, details in zip(station_rhythms, segment_details_all)
                ],
            }
            row["score"] = round(
                0.50 * phase_mean
                + 0.16 * max(0.0, ac_strength)
                + 0.22 * interval_support
                + 0.12 * float(np.clip(1.0 - residual_mean / max(beat_period, 1e-6), 0.0, 1.0)),
                6,
            )
            candidate_rows.append(row)
            previous = seen_beat.get(key)
            if previous is None or row["score"] > previous["score"]:
                seen_beat[key] = row

    best_by_beat = sorted(seen_beat.values(), key=lambda item: item["score"], reverse=True)
    selected = best_by_beat[0] if best_by_beat else None
    if selected is not None:
        selected["selected"] = True
        selected["candidate_id"] = "SELECTED"
        refinement_samples: list[float] = []
        for interval in cycle_interval_array:
            nearest_beats = max(1, int(round(float(interval) / float(selected["beat_period_s"]))))
            estimated_beat = float(interval) / nearest_beats
            if 0.72 * float(selected["beat_period_s"]) <= estimated_beat <= 1.28 * float(selected["beat_period_s"]):
                refinement_samples.append(estimated_beat)
        if refinement_samples:
            refined_beat = float(np.median(refinement_samples))
            selected["initial_beat_period_s"] = selected["beat_period_s"]
            selected["refined_beat_period_s"] = round(refined_beat, 6)
            selected["beat_period_s"] = round(refined_beat, 6)

    # Keep all competing cycle rows, but cap verbose rows after ranking.
    candidate_rows.sort(key=lambda item: item["score"], reverse=True)
    candidate_rows = candidate_rows[: max(candidate_limit * 2, candidate_limit)]
    for rank, row in enumerate(candidate_rows, start=1):
        row["rank"] = rank
        if selected is not None and abs(row["beat_period_s"] - selected["beat_period_s"]) < 1e-6 and row["cycle_period_s"] == selected["cycle_period_s"]:
            row["selected"] = True

    adjusted_beat_samples: list[float] = []
    if selected is not None:
        selected_beat = float(selected["beat_period_s"])
        for interval in cycle_interval_array:
            multiples = max(1, int(round(interval / selected_beat)))
            estimated = interval / multiples
            if 0.72 * selected_beat <= estimated <= 1.28 * selected_beat:
                adjusted_beat_samples.append(float(estimated))

    distribution_values = np.asarray(adjusted_beat_samples, dtype=float)
    beat_distribution = {
        "count": int(len(distribution_values)),
        "median_s": round(float(np.median(distribution_values)), 6) if len(distribution_values) else None,
        "p10_s": round(float(np.percentile(distribution_values, 10)), 6) if len(distribution_values) else None,
        "p90_s": round(float(np.percentile(distribution_values, 90)), 6) if len(distribution_values) else None,
        "mad_s": round(float(np.median(np.abs(distribution_values - np.median(distribution_values)))), 6)
        if len(distribution_values)
        else None,
        "values": [round(float(value), 6) for value in distribution_values[:200]],
    }

    meter_row = meter_constrained_candidate(
        station_rhythms,
        event_onset_interval_array,
        config,
        dt_s,
        average_curve,
    )
    if meter_row is not None:
        for row in candidate_rows:
            row["selected"] = False
        candidate_rows.insert(0, meter_row)
        candidate_rows = candidate_rows[: max(candidate_limit * 2, candidate_limit) + 1]
        for rank, row in enumerate(candidate_rows, start=1):
            row["rank"] = rank
        selected_beat_period = float(meter_row["beat_period_s"])
        selected_cycle_period = float(meter_row["cycle_period_s"])
        selected_score = float(meter_row["score"])
    else:
        selected_beat_period = selected["beat_period_s"] if selected else None
        selected_cycle_period = selected["cycle_period_s"] if selected else None
        selected_score = selected["score"] if selected else 0.0

    if meter_row is not None and selected_beat_period is not None:
        distribution_intervals = (
            event_onset_interval_array if len(event_onset_interval_array) else cycle_interval_array
        )
        final_beat_samples: list[float] = []
        for interval in distribution_intervals:
            nearest_beats = max(1, int(round(float(interval) / float(selected_beat_period))))
            estimated_beat = float(interval) / nearest_beats
            if 0.72 * float(selected_beat_period) <= estimated_beat <= 1.28 * float(selected_beat_period):
                final_beat_samples.append(estimated_beat)
        final_distribution = np.asarray(final_beat_samples, dtype=float)
        beat_distribution = {
            "count": int(len(final_distribution)),
            "median_s": round(float(np.median(final_distribution)), 6) if len(final_distribution) else None,
            "p10_s": round(float(np.percentile(final_distribution, 10)), 6) if len(final_distribution) else None,
            "p90_s": round(float(np.percentile(final_distribution, 90)), 6) if len(final_distribution) else None,
            "mad_s": round(
                float(np.median(np.abs(final_distribution - np.median(final_distribution)))), 6
            )
            if len(final_distribution)
            else None,
            "values": [round(float(value), 6) for value in final_distribution[:200]],
            "source_intervals": "event_onset_intervals_folded_to_selected_beat",
        }

    return {
        "selected_beat_period_s": selected_beat_period,
        "selected_cycle_period_s": selected_cycle_period,
        "selected_score": selected_score,
        "candidates": candidate_rows,
        "interval_histogram": _interval_histogram(pooled_intervals),
        "beat_interval_distribution": beat_distribution,
        "cycle_clusters": cluster_intervals(cycle_interval_array),
        "station_markers": [
            {
                "station_id": station.station_id,
                "marker_count": int(len(station.marker_times)),
                "marker_times_s": [round(float(value), 6) for value in station.marker_times],
                "ratio_peak_times_s": [round(float(value), 6) for value in station.ratio_peaks_s],
                "switch_times_s": [round(item.time_s, 6) for item in station.switches],
                "event_onset_times_s": [round(float(value), 6) for value in station.event_onset_times],
            }
            for station in station_rhythms
        ],
    }
