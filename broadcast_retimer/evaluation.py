from __future__ import annotations

from typing import Any

from .audio import DetectionResult


def compare_truth(
    detection: DetectionResult,
    truth: dict[str, Any],
) -> dict[str, Any]:
    sample_rate = detection.sample_rate
    truth_silence = [
        (
            int(item["start_sample"]),
            int(item["end_sample"]),
            item.get("label", str(index)),
        )
        for index, item in enumerate(truth.get("silence_segments", []))
    ]
    detected_silence = [
        (segment.sample_start, segment.sample_end, segment.index)
        for segment in detection.silence_segments
    ]
    silence_comparison = _compare_intervals(
        truth_silence, detected_silence, sample_rate, "silence"
    )
    truth_speech = [
        (
            int(item["start_sample"]),
            int(item["end_sample"]),
            item.get("label", str(index)),
        )
        for index, item in enumerate(truth.get("speech_segments", []))
    ]
    detected_speech = [
        (segment.sample_start, segment.sample_end, segment.index)
        for segment in detection.speech_segments
    ]
    speech_comparison = _compare_intervals(
        truth_speech, detected_speech, sample_rate, "speech"
    )
    return {
        "truth_sample_rate": int(truth.get("sample_rate", sample_rate)),
        "sample_rate_matches": int(truth.get("sample_rate", sample_rate))
        == sample_rate,
        "silence": silence_comparison,
        "speech": speech_comparison,
        "speech_rate_features_truth": truth.get("speech_rate_features"),
        "profile": truth.get("profile"),
    }


def _compare_intervals(
    truth: list[tuple[int, int, Any]],
    detected: list[tuple[int, int, Any]],
    sample_rate: int,
    kind: str,
) -> dict[str, Any]:
    matches: list[dict[str, Any]] = []
    matched_detected: set[int] = set()
    start_errors: list[float] = []
    end_errors: list[float] = []
    for truth_start, truth_end, label in truth:
        overlaps: list[tuple[int, int, Any]] = []
        for detected_index, (detected_start, detected_end, detected_label) in enumerate(
            detected
        ):
            overlap = min(truth_end, detected_end) - max(truth_start, detected_start)
            if overlap > 0:
                overlaps.append((detected_start, detected_end, detected_label))
                matched_detected.add(detected_index)
        if not overlaps:
            matches.append(
                {
                    "truth_label": label,
                    "truth_start_sample": truth_start,
                    "truth_end_sample": truth_end,
                    "detected_segments": [],
                    "start_error_ms": None,
                    "end_error_ms": None,
                    "status": "missed",
                }
            )
            continue
        aggregate_start = min(item[0] for item in overlaps)
        aggregate_end = max(item[1] for item in overlaps)
        start_error = abs(aggregate_start - truth_start) * 1000.0 / sample_rate
        end_error = abs(aggregate_end - truth_end) * 1000.0 / sample_rate
        start_errors.append(start_error)
        end_errors.append(end_error)
        matches.append(
            {
                "truth_label": label,
                "truth_start_sample": truth_start,
                "truth_end_sample": truth_end,
                "detected_start_sample": aggregate_start,
                "detected_end_sample": aggregate_end,
                "detected_segments": [
                    {
                        "start_sample": item[0],
                        "end_sample": item[1],
                        "label": item[2],
                    }
                    for item in overlaps
                ],
                "start_error_ms": round(start_error, 6),
                "end_error_ms": round(end_error, 6),
                "overlap_ms": round(
                    sum(
                        min(truth_end, item[1]) - max(truth_start, item[0])
                        for item in overlaps
                    )
                    * 1000.0
                    / sample_rate,
                    6,
                ),
                "status": "matched" if len(overlaps) == 1 else "matched_split",
            }
        )
    truth_duration = sum(max(0, end - start) for start, end, _ in truth)
    detected_duration = sum(max(0, end - start) for start, end, _ in detected)
    overlap_duration = 0
    for truth_start, truth_end, _ in truth:
        for detected_start, detected_end, _ in detected:
            overlap_duration += max(
                0, min(truth_end, detected_end) - max(truth_start, detected_start)
            )
    precision = overlap_duration / detected_duration if detected_duration else 0.0
    recall = overlap_duration / truth_duration if truth_duration else 0.0
    f1 = (
        2.0 * precision * recall / (precision + recall)
        if precision + recall > 0
        else 0.0
    )
    false_positive_intervals = [
        {
            "start_sample": start,
            "end_sample": end,
            "label": label,
        }
        for index, (start, end, label) in enumerate(detected)
        if index not in matched_detected
    ]
    missed = [item for item in matches if item["status"] == "missed"]
    return {
        "kind": kind,
        "truth_interval_count": len(truth),
        "detected_interval_count": len(detected),
        "matched_interval_count": len(matches) - len(missed),
        "missed_interval_count": len(missed),
        "false_positive_interval_count": len(false_positive_intervals),
        "truth_duration_seconds": round(truth_duration / sample_rate, 9),
        "detected_duration_seconds": round(detected_duration / sample_rate, 9),
        "overlap_duration_seconds": round(overlap_duration / sample_rate, 9),
        "precision": round(precision, 9),
        "recall": round(recall, 9),
        "f1": round(f1, 9),
        "max_start_error_ms": round(max(start_errors), 6) if start_errors else None,
        "mean_start_error_ms": (
            round(sum(start_errors) / len(start_errors), 6) if start_errors else None
        ),
        "max_end_error_ms": round(max(end_errors), 6) if end_errors else None,
        "mean_end_error_ms": (
            round(sum(end_errors) / len(end_errors), 6) if end_errors else None
        ),
        "matches": matches,
        "false_positive_intervals": false_positive_intervals,
    }
