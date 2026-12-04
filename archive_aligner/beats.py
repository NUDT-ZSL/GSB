"""Dynamic-programming beat tracking and score-measure mapping."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .util import finite_float, rounded


def _bpm_at_curve_point(points: list[tuple[float, float]], beat: float) -> float:
    if beat <= points[0][0]:
        return points[0][1]
    if beat >= points[-1][0]:
        return points[-1][1]
    for index in range(1, len(points)):
        left_beat, left_bpm = points[index - 1]
        right_beat, right_bpm = points[index]
        if left_beat <= beat <= right_beat:
            ratio = (beat - left_beat) / max(right_beat - left_beat, 1.0e-12)
            return left_bpm + ratio * (right_bpm - left_bpm)
    return points[-1][1]


def _integral_seconds(
    points: list[tuple[float, float]], beat_start: float, beat_end: float
) -> float:
    if beat_end <= beat_start:
        return 0.0
    count = max(8, int(math.ceil(beat_end - beat_start) * 16))
    edges = np.linspace(beat_start, beat_end, count + 1)
    midpoints = 0.5 * (edges[:-1] + edges[1:])
    bpms = np.asarray(
        [_bpm_at_curve_point(points, float(value)) for value in midpoints]
    )
    return float(np.sum(np.diff(edges) * 60.0 / bpms))


def score_beat_prior(score: dict[str, Any]) -> dict[str, Any]:
    sample_rate = int(score["sample_rate"])
    pre_roll = finite_float(score.get("pre_roll_seconds"), 0.4)
    beat_count = int(
        round(
            max(
                finite_float(measure.get("end_beat"), 0.0)
                for measure in score["measures"]
            )
        )
    )
    beat_count = max(1, beat_count)
    points = sorted(
        [
            (finite_float(point["beat"]), finite_float(point["bpm"]))
            for point in score["tempo_curve"]
        ],
        key=lambda item: item[0],
    )
    times = np.zeros(beat_count + 1, dtype=np.float64)
    times[0] = pre_roll
    for index in range(beat_count):
        times[index + 1] = times[index] + _integral_seconds(points, index, index + 1)
    samples = np.rint(times * sample_rate).astype(np.int64)
    bpms = np.asarray(
        [_bpm_at_curve_point(points, float(index)) for index in range(beat_count)]
    )
    return {
        "samples": samples,
        "times": times,
        "bpms": bpms,
        "beat_count": beat_count,
        "prior_bpm": rounded(float(np.median(bpms)), 6),
    }


def _estimate_period_from_envelope(
    envelope: dict[str, Any], sample_rate: int, params: dict[str, Any]
) -> float:
    strength = np.asarray(envelope["strength"], dtype=np.float64)
    hop = int(params["stft_hop"])
    bpm_min = float(params["bpm_min"])
    bpm_max = float(params["bpm_max"])
    min_lag = max(1, int(round(sample_rate * 60.0 / bpm_max / hop)))
    max_lag = min(
        max(2, int(round(sample_rate * 60.0 / bpm_min / hop))),
        max(1, strength.size // 2),
    )
    if strength.size < 3 or max_lag <= min_lag:
        return 0.5
    centred = strength - float(np.mean(strength))
    lags = np.arange(min_lag, max_lag + 1)
    scores = np.zeros(lags.size, dtype=np.float64)
    energy = float(np.sum(centred * centred))
    for index, lag in enumerate(lags):
        left = centred[:-lag]
        right = centred[lag:]
        if left.size == 0:
            continue
        scores[index] = float(np.dot(left, right)) / max(energy, 1.0e-12)
    # Remove the broad bias toward long lags and select the strongest local peak.
    local = []
    for index in range(1, len(scores) - 1):
        if scores[index] >= scores[index - 1] and scores[index] > scores[index + 1]:
            local.append(index)
    candidate_indices = local or list(range(len(scores)))
    best = max(candidate_indices, key=lambda index: float(scores[index]))
    lag = int(lags[best])
    return lag * hop / sample_rate


def _find_grid_phase(
    events: list[dict[str, Any]],
    prior_samples: np.ndarray,
    periods: np.ndarray,
    params: dict[str, Any],
) -> tuple[int, float]:
    if not events:
        return 0, 0.0
    period_median = float(np.median(periods))
    peak_samples = np.asarray(
        [float(event["peak_sample"]) for event in events], dtype=np.float64
    )
    intensities = np.asarray(
        [float(event["peak_intensity"]) for event in events], dtype=np.float64
    )
    candidate_mask = np.asarray(
        [bool(event.get("_beat_candidate", True)) for event in events],
        dtype=np.float64,
    )
    affinities = np.asarray(
        [float(event.get("_score_beat_affinity", 1.0)) for event in events],
        dtype=np.float64,
    )
    event_weights = intensities * (1.0 + 3.0 * candidate_mask) * affinities
    shift_seconds = np.linspace(
        -0.48 * period_median / params["_sample_rate"],
        0.48 * period_median / params["_sample_rate"],
        97,
    )
    best_shift = 0.0
    best_score = -float("inf")
    beat_indices = np.arange(prior_samples.size, dtype=np.float64)
    for shift in shift_seconds:
        targets = prior_samples.astype(np.float64) + shift * params["_sample_rate"]
        delta = peak_samples[None, :] - targets[:, None]
        local_periods = np.maximum(periods, 1.0)
        sigma = 0.17 * local_periods
        kernel = np.exp(-0.5 * (delta / sigma[:, None]) ** 2)
        reward = float(np.sum(kernel * event_weights[None, :]))
        # Avoid a phase choice driven only by a strong grace cluster.
        coverage = float(np.sum(np.max(kernel, axis=1) > 0.25))
        score = reward + 0.06 * coverage
        if score > best_score:
            best_score = score
            best_shift = float(shift)
    _ = beat_indices
    return int(round(best_shift * params["_sample_rate"])), float(best_score)


def _event_reward_matrix(
    frames: np.ndarray,
    events: list[dict[str, Any]],
    period_samples: float,
) -> np.ndarray:
    reward = np.zeros(frames.size, dtype=np.float64)
    if not events:
        return reward
    peak_samples = np.asarray(
        [float(event["peak_sample"]) for event in events], dtype=np.float64
    )
    intensities = np.asarray(
        [float(event["peak_intensity"]) for event in events], dtype=np.float64
    )
    candidate_weights = np.asarray(
        [
            (1.0 if bool(event.get("_beat_candidate", True)) else 0.18)
            for event in events
        ],
        dtype=np.float64,
    )
    affinities = np.asarray(
        [float(event.get("_score_beat_affinity", 1.0)) for event in events],
        dtype=np.float64,
    )
    sigma = max(1.0, 0.09 * period_samples)
    for index, sample in enumerate(frames.astype(np.float64)):
        local = np.abs(peak_samples - sample)
        if local.size == 0:
            continue
        window = local <= 0.45 * period_samples
        if np.any(window):
            kernel = np.exp(-0.5 * (local[window] / sigma) ** 2)
            reward[index] = float(
                np.max(
                    kernel
                    * intensities[window]
                    * candidate_weights[window]
                    * affinities[window]
                )
            )
    return reward


def _sample_on_prior_grid(
    prior_samples: np.ndarray, score_beat: float, offset_samples: int
) -> float:
    beat_count = prior_samples.size
    if score_beat <= 0:
        period = prior_samples[1] - prior_samples[0]
        return float(prior_samples[0] + score_beat * period + offset_samples)
    if score_beat >= beat_count - 1:
        period = prior_samples[-1] - prior_samples[-2]
        return float(
            prior_samples[-1]
            + (score_beat - (beat_count - 1)) * period
            + offset_samples
        )
    index = int(math.floor(score_beat))
    fraction = score_beat - index
    return float(
        prior_samples[index]
        + fraction * (prior_samples[index + 1] - prior_samples[index])
        + offset_samples
    )


def _annotate_score_beat_affinity(
    score: dict[str, Any],
    prior_samples: np.ndarray,
    periods: np.ndarray,
    offset_samples: int,
    events: list[dict[str, Any]],
) -> None:
    note_onsets: list[tuple[float, float]] = []
    for measure in score["measures"]:
        for note in measure.get("notes", []):
            beat = finite_float(note.get("score_beat"), 0.0)
            expected = _sample_on_prior_grid(
                prior_samples, beat, offset_samples
            )
            fraction = beat - math.floor(beat)
            on_beat = min(fraction, 1.0 - fraction) <= 0.11
            note_onsets.append((expected, 1.0 if on_beat else 0.12))
    if not note_onsets:
        for event in events:
            event["_score_beat_affinity"] = 0.7
        return
    expected_samples = np.asarray([item[0] for item in note_onsets])
    affinities = np.asarray([item[1] for item in note_onsets])
    median_period = float(np.median(periods))
    for event in events:
        peak = float(event["peak_sample"])
        local = np.abs(expected_samples - peak)
        nearest = int(np.argmin(local))
        if local[nearest] <= 0.18 * median_period:
            event["_score_beat_affinity"] = float(affinities[nearest])
        else:
            event["_score_beat_affinity"] = 0.55


def _track_beats_dp(
    prior_samples: np.ndarray,
    periods: np.ndarray,
    events: list[dict[str, Any]],
    hop: int,
    params: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray]:
    beat_count = int(periods.size)
    search_ratio = 0.48
    positions: list[np.ndarray] = []
    rewards: list[np.ndarray] = []
    for index in range(beat_count):
        period = float(periods[index])
        radius = max(2 * hop, int(round(search_ratio * period)))
        start = max(0, int(prior_samples[index]) - radius)
        end = int(prior_samples[index]) + radius
        start_frame = int(math.floor(start / hop))
        end_frame = int(math.ceil(end / hop))
        frames = np.arange(start_frame, end_frame + 1, dtype=np.int64) * hop
        positions.append(frames)
        rewards.append(_event_reward_matrix(frames, events, period))

    dp = np.full(positions[0].size, -1.0e12, dtype=np.float64)
    offset_scale = np.maximum(0.24 * periods[0], hop)
    prior_penalty = float(params["score_grid_prior_weight"])
    dp = (
        rewards[0]
        - prior_penalty
        * ((positions[0] - prior_samples[0]) / offset_scale) ** 2
    )
    backpointers: list[np.ndarray] = [
        np.full(positions[0].size, -1, dtype=np.int64)
    ]
    onset_weight = float(params["beat_onset_reward_weight"])
    tolerance_ratio = float(params["beat_transition_tolerance_ratio"])
    tempo_penalty = float(params["tempo_change_penalty"])

    for index in range(1, beat_count):
        current = positions[index]
        previous = positions[index - 1]
        delta = current[:, None] - previous[None, :]
        target_period = float(periods[index])
        sigma = max(1.0, 0.11 * target_period)
        cost = ((delta - target_period) / sigma) ** 2
        lower = (1.0 - tolerance_ratio) * target_period
        upper = (1.0 + tolerance_ratio) * target_period
        invalid = (delta < lower) | (delta > upper)
        cost = np.where(invalid, cost + 12.0, cost)
        transition = dp[None, :] - cost
        best_previous = np.argmax(transition, axis=1)
        best_cost = transition[np.arange(current.size), best_previous]
        tempo_term = np.zeros(current.size, dtype=np.float64)
        if index >= 2:
            previous_period = float(periods[index - 1])
            ratio = abs(target_period - previous_period) / max(previous_period, 1.0)
            tempo_term = np.full(
                current.size, tempo_penalty * min(ratio, 0.5)
            )
        offset_scale_current = np.maximum(0.24 * target_period, hop)
        dp = (
            onset_weight * rewards[index]
            + best_cost
            - prior_penalty
            * ((current - prior_samples[index]) / offset_scale_current) ** 2
            - tempo_term
        )
        backpointers.append(best_previous.astype(np.int64))

    selected = np.empty(beat_count, dtype=np.int64)
    selected[-1] = int(np.argmax(dp))
    for index in range(beat_count - 1, 0, -1):
        selected[index - 1] = int(backpointers[index][selected[index]])
    samples = np.asarray(
        [positions[index][selected[index]] for index in range(beat_count)],
        dtype=np.int64,
    )
    track_rewards = np.asarray(
        [rewards[index][selected[index]] for index in range(beat_count)],
        dtype=np.float64,
    )
    return samples, track_rewards


def track_beats(
    score: dict[str, Any],
    envelope: dict[str, Any],
    events: list[dict[str, Any]],
    sample_rate: int,
    params: dict[str, Any],
) -> dict[str, Any]:
    prior = score_beat_prior(score)
    prior_samples = prior["samples"][:-1].copy()
    next_samples = prior["samples"][1:]
    periods = np.maximum(1.0, np.diff(prior["samples"].astype(np.float64))[: prior["beat_count"]])
    phase_params = dict(params)
    phase_params["_sample_rate"] = sample_rate
    offset_samples, phase_score = _find_grid_phase(
        events, prior_samples, periods, phase_params
    )
    _annotate_score_beat_affinity(
        score, prior_samples, periods, offset_samples, events
    )
    offset_samples, phase_score = _find_grid_phase(
        events, prior_samples, periods, phase_params
    )
    shifted_prior = prior_samples + offset_samples
    tracked_samples, reward_support = _track_beats_dp(
        shifted_prior, periods, events, int(params["stft_hop"]), params
    )
    try:
        period_estimate = _estimate_period_from_envelope(envelope, sample_rate, params)
    except Exception:
        period_estimate = float(np.median(periods) / sample_rate)

    beats: list[dict[str, Any]] = []
    local_period_values: list[float] = []
    local_confidence: list[float] = []
    local_centers: list[float] = []
    low_count = 0
    max_support = max(
        [float(event["peak_intensity"]) for event in events] or [1.0]
    )
    for index in range(prior["beat_count"]):
        sample = int(tracked_samples[index])
        if index + 1 < prior["beat_count"]:
            next_sample = int(tracked_samples[index + 1])
        else:
            next_sample = int(round(sample + float(periods[-1])))
        period_samples = max(1, next_sample - sample)
        bpm = sample_rate * 60.0 / period_samples
        target = int(shifted_prior[index])
        nearest_event = None
        nearest_distance = None
        for event in events:
            distance = abs(int(event["peak_sample"]) - sample)
            if nearest_distance is None or distance < nearest_distance:
                nearest_distance = distance
                nearest_event = event
        support = 0.0
        if nearest_event is not None and nearest_distance is not None:
            sigma = max(1.0, 0.10 * float(periods[index]))
            gaussian = math.exp(-0.5 * (nearest_distance / sigma) ** 2)
            candidate_weight = (
                1.0 if nearest_event.get("_beat_candidate", True) else 0.18
            )
            support = min(
                1.0,
                gaussian
                * float(nearest_event["peak_intensity"])
                / max(max_support, 1.0e-12)
                * (1.0 + 1.5 * candidate_weight),
            )
        support = max(support, float(reward_support[index]))
        offset = sample - target
        offset_ratio = abs(offset) / max(float(periods[index]), 1.0)
        prior_period = float(periods[index])
        tempo_change = abs(period_samples - prior_period) / max(prior_period, 1.0)
        confidence = (
            0.38
            + 0.43 * min(1.0, support)
            + 0.12 * max(0.0, 1.0 - offset_ratio)
            + 0.07 * max(0.0, 1.0 - min(1.0, tempo_change / 0.4))
        )
        confidence = float(np.clip(confidence, 0.0, 0.995))
        reasons: list[str] = []
        if support < float(params["low_confidence_support"]):
            reasons.append("weak_or_absent_onset_support")
        if offset_ratio > float(params["low_confidence_offset_ratio"]):
            reasons.append("large_grid_offset")
        if tempo_change > float(params["low_confidence_tempo_change"]):
            reasons.append("abrupt_local_tempo_change")
        if confidence < 0.46:
            reasons.append("low_combined_confidence")
        low_confidence = bool(reasons)
        if low_confidence:
            low_count += 1
        beats.append(
            {
                "bpm": rounded(bpm, 6),
                "confidence": rounded(confidence, 6),
                "grid_target_sample": target,
                "index": index,
                "low_confidence": low_confidence,
                "low_confidence_reasons": reasons,
                "nearest_onset_distance_samples": (
                    int(nearest_distance) if nearest_distance is not None else None
                ),
                "nearest_onset_event_id": (
                    str(nearest_event["event_id"]) if nearest_event is not None else None
                ),
                "offset_samples": int(offset),
                "onset_support": rounded(support, 6),
                "period_samples": int(period_samples),
                "period_seconds": rounded(period_samples / sample_rate, 6),
                "sample": sample,
                "score_beat": index,
                "seconds": rounded(sample / sample_rate, 6),
                "tempo_change_ratio": rounded(tempo_change, 6),
            }
        )
        if index + 1 < prior["beat_count"]:
            local_period_values.append(period_samples / sample_rate)
            local_confidence.append(confidence)
            local_centers.append((sample + next_sample) * 0.5 / sample_rate)

    return {
        "beats": beats,
        "initial_period_confidence": rounded(
            float(local_confidence[0]) if local_confidence else 0.0, 6
        ),
        "initial_period_seconds": rounded(
            float(np.median(periods) / sample_rate), 6
        ),
        "initial_tempo_bpm": rounded(
            sample_rate * 60.0 / float(np.median(periods)), 6
        ),
        "local_period_track": {
            "center_seconds": [rounded(value, 6) for value in local_centers],
            "confidence": [rounded(value, 6) for value in local_confidence],
            "period_seconds": [rounded(value, 6) for value in local_period_values],
        },
        "low_confidence_beat_count": low_count,
        "prior_bpm": rounded(prior["prior_bpm"], 6),
        "phase_search": {
            "offset_samples": int(offset_samples),
            "score": rounded(phase_score, 6),
        },
        "envelope_period_estimates": {
            "seconds": rounded(period_estimate, 6),
            "bpm": rounded(60.0 / max(period_estimate, 1.0e-9), 6),
        },
    }


def sample_at_score_beat(beats: list[dict[str, Any]], beat: float) -> int:
    if not beats:
        return 0
    if beat <= 0:
        first = beats[0]
        period = first["period_samples"]
        return int(round(first["sample"] + beat * period))
    if beat >= len(beats):
        last = beats[-1]
        return int(round(last["sample"] + (beat - (len(beats) - 1)) * last["period_samples"]))
    index = int(math.floor(beat))
    fraction = beat - index
    if index + 1 < len(beats):
        return int(
            round(
                beats[index]["sample"]
                + fraction
                * (beats[index + 1]["sample"] - beats[index]["sample"])
            )
        )
    return int(round(beats[index]["sample"] + fraction * beats[index]["period_samples"]))


def map_measures(
    score: dict[str, Any],
    beats: list[dict[str, Any]],
    prior_beats: np.ndarray,
    sample_rate: int,
    params: dict[str, Any],
) -> dict[str, Any]:
    measures: list[dict[str, Any]] = []
    uncertainty_flags: list[str] = []
    for measure in score["measures"]:
        number = int(measure["number"])
        start_beat = finite_float(measure.get("start_beat"), 0.0)
        end_beat = finite_float(measure.get("end_beat"), 0.0)
        measure_beats = finite_float(measure.get("beats"), end_beat - start_beat)
        beat_positions = [
            start_beat + offset
            for offset in range(int(round(measure_beats)))
            if start_beat + offset <= end_beat + 1.0e-9
        ]
        actual_beats: list[dict[str, Any]] = []
        for beat_position in beat_positions:
            integer_index = int(round(beat_position))
            if 0 <= integer_index < len(beats):
                beat = beats[integer_index]
                actual_beats.append(
                    {
                        "beat_in_measure": int(
                            round(beat_position - start_beat)
                        )
                        + 1,
                        "beat_source": "measured_beat",
                        "confidence": beat["confidence"],
                        "low_confidence": beat["low_confidence"],
                        "low_confidence_reasons": list(
                            beat["low_confidence_reasons"]
                        ),
                        "nearest_onset_event_id": beat[
                            "nearest_onset_event_id"
                        ],
                        "offset_samples": beat["offset_samples"],
                        "onset_support": beat["onset_support"],
                        "sample": sample_at_score_beat(beats, beat_position),
                        "score_beat": int(round(beat_position)),
                        "seconds": rounded(
                            sample_at_score_beat(beats, beat_position)
                            / sample_rate,
                            6,
                        ),
                    }
                )
            else:
                actual_beats.append(
                    {
                        "beat_in_measure": int(
                            round(beat_position - start_beat)
                        )
                        + 1,
                        "beat_source": "score_prior_interpolation",
                        "confidence": 0.0,
                        "low_confidence": True,
                        "low_confidence_reasons": ["beat_outside_measured_grid"],
                        "nearest_onset_event_id": None,
                        "offset_samples": 0,
                        "onset_support": 0.0,
                        "sample": sample_at_score_beat(beats, beat_position),
                        "score_beat": int(round(beat_position)),
                        "seconds": rounded(
                            sample_at_score_beat(beats, beat_position)
                            / sample_rate,
                            6,
                        ),
                    }
                )

        start_sample = sample_at_score_beat(beats, start_beat)
        end_sample = sample_at_score_beat(beats, end_beat)
        expected_start = (
            int(prior_beats[int(round(start_beat))])
            if 0 <= int(round(start_beat)) < len(prior_beats)
            else start_sample
        )
        deviation = start_sample - expected_start
        flags: list[str] = []
        for beat in actual_beats[:-1]:
            if beat["low_confidence"]:
                flags.append("low_confidence_beat_in_measure")
                break
        support_values = [float(beat["onset_support"]) for beat in actual_beats]
        support_floor = float(params["low_confidence_support"])
        if support_values and support_values[0] < support_floor:
            flags.append("weak_or_absent_start_onset")
        if support_values and support_values[-1] < support_floor:
            flags.append("weak_or_absent_end_onset")
        if support_values and max(support_values) < support_floor:
            flags.append("sustained_or_unclear_beat_support")
        intervals = [
            actual_beats[index + 1]["sample"] - actual_beats[index]["sample"]
            for index in range(len(actual_beats) - 1)
        ]
        if intervals:
            median_interval = float(np.median(intervals))
            if max(intervals) > 1.35 * median_interval:
                flags.append("possible_missing_beat")
        if measure_beats + 1.0e-9 < finite_float(
            score.get("beats_per_measure"), 4.0
        ):
            flags.append("pickup_measure")
        if finite_float(score.get("pickup_beats"), 0.0) > 0 and measure == score["measures"][0]:
            flags.append("pickup_or_anacrusis")
        if intervals and max(intervals) > 1.55 * float(
            np.median([beat["period_samples"] for beat in beats])
        ):
            flags.append("elongated_or_held_beat")
        if start_beat < 0:
            flags.append("negative_or_pickup_score_beat")
        flags = list(dict.fromkeys(flags))
        uncertainty_ms = max(
            [
                abs(float(beat["offset_samples"]))
                / sample_rate
                * 1000.0
                * (1.0 + (1.0 - float(beat["confidence"])))
                for beat in actual_beats
            ]
            + [deviation / sample_rate * 1000.0]
        )
        nearest_start = min(
            beats,
            key=lambda beat: abs(int(beat["sample"]) - start_sample),
            default=None,
        )
        measures.append(
            {
                "actual_beats": actual_beats,
                "beats": measure_beats,
                "boundary_deviation_ms": rounded(
                    deviation / sample_rate * 1000.0, 6
                ),
                "boundary_deviation_samples": int(deviation),
                "boundary_uncertainty_ms": rounded(uncertainty_ms, 6),
                "duration_seconds": rounded(
                    (end_sample - start_sample) / sample_rate, 6
                ),
                "end_beat": end_beat,
                "end_sample": end_sample,
                "end_seconds": rounded(end_sample / sample_rate, 6),
                "end_source": "measured_beat",
                "measure": number,
                "nearest_start_onset_distance_samples": (
                    abs(int(nearest_start["sample"]) - start_sample)
                    if nearest_start is not None
                    else 0
                ),
                "nearest_start_onset_event_id": (
                    nearest_start["nearest_onset_event_id"]
                    if nearest_start is not None
                    else None
                ),
                "score_beat_positions": [
                    int(round(value)) for value in beat_positions
                ],
                "start_beat": start_beat,
                "start_sample": start_sample,
                "start_seconds": rounded(start_sample / sample_rate, 6),
                "start_source": "measured_beat",
                "uncertain": bool(flags),
                "uncertainty_flags": flags,
            }
        )
        uncertainty_flags.extend(flags)
    return {
        "measure_count": len(measures),
        "measures": measures,
        "uncertain_measure_count": sum(
            1 for measure in measures if measure["uncertain"]
        ),
    }

