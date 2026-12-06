"""Comparisons against embedded pulse and subtitle ground truth."""

from __future__ import annotations

from typing import Any


def _overlap(start_a: int, end_a: int, start_b: int, end_b: int) -> int:
    return max(0, min(end_a, end_b) - max(start_a, start_b))


def _center(item: dict[str, Any]) -> float:
    return (int(item["start_sample"]) + int(item["end_sample"])) / 2.0


def compare_pulses(
    detected_intervals: list[dict[str, Any]],
    truth_pulses: list[dict[str, Any]],
    *,
    tolerance_samples: int,
) -> dict[str, Any]:
    pairs: list[dict[str, Any]] = []
    matched_detected: set[int] = set()
    matched_truth: set[int] = set()
    candidates: list[tuple[int, int, int, float]] = []
    for truth_index, truth in enumerate(truth_pulses):
        for detected_index, detected in enumerate(detected_intervals):
            overlap = _overlap(
                int(truth["start_sample"]),
                int(truth["end_sample"]),
                int(detected["start_sample"]),
                int(detected["end_sample"]),
            )
            distance = abs(_center(truth) - _center(detected))
            if overlap > 0 or distance <= tolerance_samples:
                candidates.append((overlap, -int(distance), truth_index, detected_index))
    candidates.sort(reverse=True)
    for overlap, negative_distance, truth_index, detected_index in candidates:
        if truth_index in matched_truth or detected_index in matched_detected:
            continue
        truth = truth_pulses[truth_index]
        detected = detected_intervals[detected_index]
        matched_truth.add(truth_index)
        matched_detected.add(detected_index)
        pairs.append(
            {
                "truth_pulse_id": truth.get("pulse_id"),
                "detected_interval_id": detected.get("interval_id"),
                "round_id": detected.get("round_id") or truth.get("round_id"),
                "overlap_samples": overlap,
                "center_distance_samples": abs(_center(truth) - _center(detected)),
                "truth_start_sample": truth["start_sample"],
                "truth_end_sample": truth["end_sample"],
                "detected_start_sample": detected["start_sample"],
                "detected_end_sample": detected["end_sample"],
                "start_bias_samples": int(detected["start_sample"]) - int(truth["start_sample"]),
                "end_bias_samples": int(detected["end_sample"]) - int(truth["end_sample"]),
            }
        )
    misses = [
        {
            "truth_pulse_id": truth.get("pulse_id"),
            "round_id": truth.get("round_id"),
            "start_sample": truth["start_sample"],
            "end_sample": truth["end_sample"],
            "peak_sample": truth.get("peak_sample"),
        }
        for index, truth in enumerate(truth_pulses)
        if index not in matched_truth
    ]
    false_alarms = [
        {
            "detected_interval_id": detected.get("interval_id"),
            "round_id": detected.get("round_id"),
            "start_sample": detected["start_sample"],
            "end_sample": detected["end_sample"],
            "peak_amplitude": detected.get("peak_amplitude"),
        }
        for index, detected in enumerate(detected_intervals)
        if index not in matched_detected
    ]
    hit_count = len(pairs)
    truth_count = len(truth_pulses)
    detected_count = len(detected_intervals)
    precision = hit_count / detected_count if detected_count else (1.0 if truth_count == 0 else 0.0)
    recall = hit_count / truth_count if truth_count else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "truth_count": truth_count,
        "detected_count": detected_count,
        "hit_count": hit_count,
        "miss_count": len(misses),
        "false_alarm_count": len(false_alarms),
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "hit_rate": round(recall, 6),
        "miss_rate": round(1.0 - recall, 6) if truth_count else 0.0,
        "false_alarm_rate": (
            round(len(false_alarms) / detected_count, 6) if detected_count else 0.0
        ),
        "f1": round(f1, 6),
        "pairs": pairs,
        "misses": misses,
        "false_alarms": false_alarms,
    }


def compare_cues(
    cues: list[dict[str, Any]],
    truth_cues: list[dict[str, Any]],
    *,
    tolerance_samples: int,
) -> dict[str, Any]:
    candidates: list[tuple[int, int, int, int]] = []
    for truth_index, truth in enumerate(truth_cues):
        for cue_index, cue in enumerate(cues):
            overlap = _overlap(
                int(truth["start_sample"]),
                int(truth["end_sample"]),
                int(cue["start_sample"]),
                int(cue["end_sample"]),
            )
            distance = abs(_center(truth) - _center(cue))
            if overlap > 0 or distance <= tolerance_samples:
                candidates.append((overlap, -int(distance), truth_index, cue_index))
    candidates.sort(reverse=True)
    matched_truth: set[int] = set()
    matched_cues: set[int] = set()
    pairs: list[dict[str, Any]] = []
    for overlap, negative_distance, truth_index, cue_index in candidates:
        if truth_index in matched_truth or cue_index in matched_cues:
            continue
        truth = truth_cues[truth_index]
        cue = cues[cue_index]
        matched_truth.add(truth_index)
        matched_cues.add(cue_index)
        pairs.append(
            {
                "truth_cue_id": truth.get("truth_cue_id"),
                "cue_id": cue.get("cue_id"),
                "round_id": truth.get("round_id"),
                "speaker": cue.get("speaker"),
                "truth_start_sample": truth["start_sample"],
                "truth_end_sample": truth["end_sample"],
                "cue_start_sample": cue["start_sample"],
                "cue_end_sample": cue["end_sample"],
                "start_bias_samples": int(cue["start_sample"]) - int(truth["start_sample"]),
                "end_bias_samples": int(cue["end_sample"]) - int(truth["end_sample"]),
                "duration_bias_samples": int(cue["end_sample"]) - int(cue["start_sample"])
                - (int(truth["end_sample"]) - int(truth["start_sample"])),
                "overlap_samples": overlap,
            }
        )
    missing = [
        truth
        for index, truth in enumerate(truth_cues)
        if index not in matched_truth
    ]
    extra = [cue for index, cue in enumerate(cues) if index not in matched_cues]
    biases = [
        abs(pair["start_bias_samples"])
        for pair in pairs
    ] + [
        abs(pair["end_bias_samples"])
        for pair in pairs
    ]
    return {
        "truth_count": len(truth_cues),
        "generated_count": len(cues),
        "matched_count": len(pairs),
        "missing_count": len(missing),
        "extra_count": len(extra),
        "max_abs_boundary_bias_samples": max(biases) if biases else None,
        "max_abs_boundary_bias_ms": (
            None if not biases else None
        ),
        "pairs": pairs,
        "missing": missing,
        "extra": extra,
    }
