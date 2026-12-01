from __future__ import annotations

from typing import Any

import numpy as np

from .util import angular_error_deg


def _distribution(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "min": None, "median": None, "mean": None, "p95": None, "max": None}
    array = np.asarray(values, dtype=np.float64)
    return {
        "count": int(len(values)),
        "min": round(float(np.min(array)), 4),
        "median": round(float(np.median(array)), 4),
        "mean": round(float(np.mean(array)), 4),
        "p95": round(float(np.percentile(array, 95)), 4),
        "max": round(float(np.max(array)), 4),
    }


def evaluate_against_truth(events: list[dict[str, Any]], annotation: dict[str, Any],
                           mappings: list[dict[str, Any]] | None = None,
                           time_tolerance_s: float = 0.35,
                           azimuth_tolerance_deg: float = 10.0) -> dict[str, Any]:
    truth_events = annotation.get("events", [])
    pair_candidates: list[tuple[float, float, int, str]] = []
    for truth_index, truth in enumerate(truth_events):
        for event in events:
            if event["event_type"] != truth["event_type"]:
                continue
            overlap = max(0.0, min(float(event["end_s"]), float(truth["end_s"]))
                          - max(float(event["start_s"]), float(truth["start_s"])))
            if overlap <= 0:
                continue
            union = max(float(event["end_s"]), float(truth["end_s"])) - min(
                float(event["start_s"]), float(truth["start_s"])
            )
            iou = overlap / max(union, 1e-9)
            pair_candidates.append((iou, overlap, truth_index, event["event_id"]))
    pair_candidates.sort(reverse=True, key=lambda item: (item[0], item[1]))

    matched_truth: set[int] = set()
    matched_events: set[str] = set()
    matches: list[dict[str, Any]] = []
    for iou, overlap, truth_index, event_id in pair_candidates:
        if truth_index in matched_truth or event_id in matched_events:
            continue
        truth = truth_events[truth_index]
        event = next(item for item in events if item["event_id"] == event_id)
        localization = event.get("localization", {})
        estimated_az = float(localization.get("solver_azimuth_deg", event.get("solver_azimuth_deg", 0.0)))
        az_error = angular_error_deg(estimated_az, float(truth["azimuth_deg"]))
        start_error = float(event["start_s"]) - float(truth["start_s"])
        end_error = float(event["end_s"]) - float(truth["end_s"])
        time_pass = abs(start_error) <= time_tolerance_s
        azimuth_pass = az_error <= azimuth_tolerance_deg
        match = {
            "truth_event_id": truth["truth_event_id"],
            "config_event_id": truth.get("config_event_id"),
            "event_id": event_id,
            "event_type": truth["event_type"],
            "truth_start_s": truth["start_s"],
            "detected_start_s": event["start_s"],
            "start_error_s": round(start_error, 4),
            "truth_end_s": truth["end_s"],
            "detected_end_s": event["end_s"],
            "end_error_s": round(end_error, 4),
            "temporal_iou": round(float(iou), 4),
            "time_within_tolerance": bool(time_pass),
            "truth_azimuth_deg": truth["azimuth_deg"],
            "estimated_azimuth_deg": estimated_az,
            "azimuth_error_deg": round(az_error, 3),
            "azimuth_within_tolerance": bool(azimuth_pass),
            "geometry_cross_check_diff_deg": localization.get("geometry_cross_check_diff_deg"),
            "localization_confidence": localization.get("azimuth_confidence"),
            "low_confidence": localization.get("low_confidence", False),
        }
        matches.append(match)
        matched_truth.add(truth_index)
        matched_events.add(event_id)

    missing_truth = [
        {
            "truth_event_id": truth["truth_event_id"],
            "config_event_id": truth.get("config_event_id"),
            "event_type": truth["event_type"],
            "start_s": truth["start_s"],
            "end_s": truth["end_s"],
            "reason": "处理链未在同类型事件中找到时间重叠候选",
        }
        for index, truth in enumerate(truth_events) if index not in matched_truth
    ]
    false_detected = [
        {
            "event_id": event["event_id"],
            "event_type": event["event_type"],
            "start_s": event["start_s"],
            "end_s": event["end_s"],
            "reason": "未与内嵌真值事件按类型和时间重叠配对",
        }
        for event in events if event["event_id"] not in matched_events
    ]

    time_errors = [abs(item["start_error_s"]) for item in matches]
    azimuth_errors = [item["azimuth_error_deg"] for item in matches]
    azimuth_exceedances = [
        {
            "event_id": item["event_id"],
            "truth_event_id": item["truth_event_id"],
            "azimuth_error_deg": item["azimuth_error_deg"],
            "threshold_deg": azimuth_tolerance_deg,
        }
        for item in matches if not item["azimuth_within_tolerance"]
    ]

    mapping_by_event = {item["event_id"]: item["step_id"] for item in (mappings or [])}
    expected_alignment: list[dict[str, Any]] = []
    for match in matches:
        truth = next(item for item in truth_events if item["truth_event_id"] == match["truth_event_id"])
        planned_step = truth.get("planned_step_id")
        if planned_step is None:
            continue
        actual_step = mapping_by_event.get(match["event_id"])
        expected_match = truth.get("expected_match")
        if expected_match is True:
            alignment_ok = actual_step == planned_step
        elif expected_match is False:
            alignment_ok = actual_step is None or actual_step != planned_step
        else:
            alignment_ok = True
        expected_alignment.append({
            "truth_event_id": match["truth_event_id"],
            "event_id": match["event_id"],
            "planned_step_id": planned_step,
            "expected_match": expected_match,
            "actual_mapped_step_id": actual_step,
            "alignment_ok": bool(alignment_ok),
        })

    return {
        "truth_count": len(truth_events),
        "detected_count": len(events),
        "matched_count": len(matches),
        "detection_recall": round(len(matches) / max(1, len(truth_events)), 4),
        "detection_precision": round(len(matches) / max(1, len(events)), 4),
        "time_tolerance_s": time_tolerance_s,
        "azimuth_tolerance_deg": azimuth_tolerance_deg,
        "time_start_error_distribution": _distribution(time_errors),
        "azimuth_error_distribution": _distribution(azimuth_errors),
        "matches": sorted(matches, key=lambda item: item["truth_start_s"]),
        "missing_truth": missing_truth,
        "false_detected": false_detected,
        "azimuth_exceedances": azimuth_exceedances,
        "expected_plan_alignment": expected_alignment,
        "all_expected_plan_alignment_ok": all(item["alignment_ok"] for item in expected_alignment),
        "all_expected_alignment_ok": all(item["alignment_ok"] for item in expected_alignment),
    }
