"""Truth/event/reference comparison and grouped error accounting."""

from __future__ import annotations

from collections import defaultdict

import numpy as np


EVENT_TYPES = ("start_stop", "door_chime", "motor_whine", "impact")


def _span(event: dict) -> tuple[int, int]:
    return int(event["start_sample"]), int(event["end_sample"])


def match_event_lists(
    truth: list[dict], detected: list[dict], min_truth_overlap: float = 0.30
) -> tuple[list[tuple[int, int, float]], list[int], list[int]]:
    """Greedily match events by temporal intersection and return unmatched indices."""

    pairs: list[tuple[int, int, int, float]] = []
    for truth_index, truth_event in enumerate(truth):
        truth_start, truth_end = _span(truth_event)
        truth_length = max(truth_end - truth_start, 1)
        for detected_index, detected_event in enumerate(detected):
            detected_start, detected_end = _span(detected_event)
            intersection = max(
                0, min(truth_end, detected_end) - max(truth_start, detected_start)
            )
            if intersection <= 0:
                continue
            detected_length = max(detected_end - detected_start, 1)
            iou = intersection / max(truth_length + detected_length - intersection, 1)
            overlap_of_truth = intersection / truth_length
            if overlap_of_truth >= min_truth_overlap or iou >= 0.18:
                pairs.append((intersection, truth_index, detected_index, iou))
    pairs.sort(reverse=True)
    used_truth: set[int] = set()
    used_detected: set[int] = set()
    matched: list[tuple[int, int, float]] = []
    for _, truth_index, detected_index, iou in pairs:
        if truth_index in used_truth or detected_index in used_detected:
            continue
        used_truth.add(truth_index)
        used_detected.add(detected_index)
        matched.append((truth_index, detected_index, float(iou)))
    unmatched_truth = [index for index in range(len(truth)) if index not in used_truth]
    unmatched_detected = [
        index for index in range(len(detected)) if index not in used_detected
    ]
    return sorted(matched), unmatched_truth, unmatched_detected


def _safe_ratio(numerator: float, denominator: float) -> float:
    return float(numerator / denominator) if denominator else 0.0


def _group_event_metrics(
    truth: list[dict], detected: list[dict], noise_tier: str, matched: list, unmatched_truth, unmatched_detected
) -> dict:
    groups: dict[tuple[str, str], dict] = {}
    for event_type in EVENT_TYPES:
        groups[(event_type, noise_tier)] = {
            "event_type": event_type,
            "noise_tier": noise_tier,
            "truth_count": 0,
            "detected_count": 0,
            "true_positives": 0,
            "false_negatives": 0,
            "false_positives": 0,
            "type_correct": 0,
            "modulation_correct": 0,
            "boundary_error_ms": [],
            "start_error_ms": [],
            "end_error_ms": [],
            "false_positives_by_predicted_type": defaultdict(int),
        }
    for truth_event in truth:
        key = (truth_event["event_type"], noise_tier)
        if key not in groups:
            groups[key] = {
                "event_type": truth_event["event_type"],
                "noise_tier": noise_tier,
                "truth_count": 0,
                "detected_count": 0,
                "true_positives": 0,
                "false_negatives": 0,
                "false_positives": 0,
                "type_correct": 0,
                "modulation_correct": 0,
                "boundary_error_ms": [],
                "start_error_ms": [],
                "end_error_ms": [],
                "false_positives_by_predicted_type": defaultdict(int),
            }
        groups[key]["truth_count"] += 1
    for detected_event in detected:
        key = (detected_event.get("event_type", "unknown"), noise_tier)
        if key not in groups:
            groups[key] = {
                "event_type": detected_event.get("event_type", "unknown"),
                "noise_tier": noise_tier,
                "truth_count": 0,
                "detected_count": 0,
                "true_positives": 0,
                "false_negatives": 0,
                "false_positives": 0,
                "type_correct": 0,
                "modulation_correct": 0,
                "boundary_error_ms": [],
                "start_error_ms": [],
                "end_error_ms": [],
                "false_positives_by_predicted_type": defaultdict(int),
            }
        groups[key]["detected_count"] += 1
    for truth_index, detected_index, _ in matched:
        truth_event = truth[truth_index]
        detected_event = detected[detected_index]
        group = groups[(truth_event["event_type"], noise_tier)]
        group["true_positives"] += 1
        if detected_event.get("event_type") == truth_event["event_type"]:
            group["type_correct"] += 1
        if detected_event.get("modulation_type") == truth_event["modulation_type"]:
            group["modulation_correct"] += 1
        ts, te = _span(truth_event)
        ds, de = _span(detected_event)
        sample_rate = int(truth_event.get("sample_rate", 16_000))
        boundary = (abs(ds - ts) + abs(de - te)) / 2.0 / sample_rate * 1000.0
        group["boundary_error_ms"].append(float(boundary))
        group["start_error_ms"].append(abs(ds - ts) / sample_rate * 1000.0)
        group["end_error_ms"].append(abs(de - te) / sample_rate * 1000.0)
    for truth_index in unmatched_truth:
        truth_event = truth[truth_index]
        groups[(truth_event["event_type"], noise_tier)]["false_negatives"] += 1
    for detected_index in unmatched_detected:
        detected_event = detected[detected_index]
        predicted_type = detected_event.get("event_type", "unknown")
        group = groups.get((predicted_type, noise_tier))
        if group is None:
            group = groups[(predicted_type, noise_tier)]
        group["false_positives"] += 1
        group["false_positives_by_predicted_type"][predicted_type] += 1
    rendered = []
    for group in groups.values():
        errors = group.pop("boundary_error_ms")
        start_errors = group.pop("start_error_ms")
        end_errors = group.pop("end_error_ms")
        group["boundary_mean_ms"] = round(float(np.mean(errors)), 3) if errors else None
        group["boundary_median_ms"] = round(float(np.median(errors)), 3) if errors else None
        group["boundary_max_ms"] = round(float(np.max(errors)), 3) if errors else None
        group["start_boundary_median_ms"] = (
            round(float(np.median(start_errors)), 3) if start_errors else None
        )
        group["end_boundary_median_ms"] = (
            round(float(np.median(end_errors)), 3) if end_errors else None
        )
        group["miss_rate"] = round(
            _safe_ratio(group["false_negatives"], group["truth_count"]), 5
        )
        group["false_positive_rate"] = round(
            _safe_ratio(group["false_positives"], group["detected_count"]), 5
        )
        group["recall"] = round(
            _safe_ratio(group["true_positives"], group["truth_count"]), 5
        )
        group["precision"] = round(
            _safe_ratio(
                group["true_positives"],
                group["true_positives"] + group["false_positives"],
            ),
            5,
        )
        group["type_accuracy"] = round(
            _safe_ratio(group["type_correct"], group["true_positives"]), 5
        )
        group["modulation_accuracy"] = round(
            _safe_ratio(group["modulation_correct"], group["true_positives"]), 5
        )
        group["false_positives_by_predicted_type"] = dict(
            group["false_positives_by_predicted_type"]
        )
        rendered.append(group)
    return rendered


def evaluate_scenario(
    truth: dict,
    detected: list[dict],
    reference: list[dict],
    primary_features: dict,
    reference_features: dict,
    sample_rate: int,
) -> dict:
    truth_events = [
        {**event, "sample_rate": sample_rate} for event in truth["events"]
    ]
    tier = truth["noise_tier"]
    matched, unmatched_truth, unmatched_detected = match_event_lists(
        truth_events, detected
    )
    truth_event_pairs = []
    for truth_index, detected_index, iou in matched:
        truth_event = truth_events[truth_index]
        detected_event = detected[detected_index]
        ts, te = _span(truth_event)
        ds, de = _span(detected_event)
        truth_event_pairs.append(
            {
                "truth_event_id": truth_event.get("event_id"),
                "detected_event_id": detected_event.get("detected_id"),
                "truth_event_type": truth_event.get("event_type"),
                "detected_event_type": detected_event.get("event_type"),
                "truth_modulation_type": truth_event.get("modulation_type"),
                "detected_modulation_type": detected_event.get("modulation_type"),
                "type_correct": detected_event.get("event_type")
                == truth_event.get("event_type"),
                "modulation_correct": detected_event.get("modulation_type")
                == truth_event.get("modulation_type"),
                "iou": round(float(iou), 5),
                "truth_start_sample": ts,
                "truth_end_sample": te,
                "detected_start_sample": ds,
                "detected_end_sample": de,
                "start_boundary_error_ms": round(abs(ds - ts) / sample_rate * 1000.0, 3),
                "end_boundary_error_ms": round(abs(de - te) / sample_rate * 1000.0, 3),
            }
        )
    groups = _group_event_metrics(
        truth_events, detected, tier, matched, unmatched_truth, unmatched_detected
    )

    ref_truth_matched, ref_unmatched_truth, ref_unmatched = match_event_lists(
        truth_events, reference
    )
    ref_groups = _group_event_metrics(
        truth_events, reference, tier, ref_truth_matched, ref_unmatched_truth, ref_unmatched
    )

    main_vs_ref_matched, main_unmatched, ref_only = match_event_lists(detected, reference)
    main_ref_boundaries = []
    main_ref_start_errors = []
    main_ref_end_errors = []
    boundary_pairs = []
    for main_index, ref_index, _ in main_vs_ref_matched:
        ts, te = _span(detected[main_index])
        rs, re = _span(reference[ref_index])
        start_error_ms = abs(ts - rs) / sample_rate * 1000.0
        end_error_ms = abs(te - re) / sample_rate * 1000.0
        main_ref_start_errors.append(start_error_ms)
        main_ref_end_errors.append(end_error_ms)
        boundary = (start_error_ms + end_error_ms) / 2.0
        main_ref_boundaries.append(boundary)
        boundary_pairs.append(
            {
                "primary_event_id": detected[main_index]["detected_id"],
                "reference_event_id": reference[ref_index]["detected_id"],
                "event_type": detected[main_index].get("event_type"),
                "reference_event_type": reference[ref_index].get("event_type"),
                "primary_start_sample": ts,
                "primary_end_sample": te,
                "reference_start_sample": rs,
                "reference_end_sample": re,
                "start_boundary_error_ms": round(start_error_ms, 3),
                "end_boundary_error_ms": round(end_error_ms, 3),
                "boundary_error_ms": round(boundary, 3),
            }
        )
    comparison_by_type: dict[str, dict] = {}
    for pair in boundary_pairs:
        event_type = pair["event_type"] or "unknown"
        item = comparison_by_type.setdefault(
            event_type,
            {
                "event_type": event_type,
                "primary_count": 0,
                "reference_count": 0,
                "matched_events": 0,
                "primary_only": 0,
                "reference_only": 0,
                "boundary_errors_ms": [],
            },
        )
        item["matched_events"] += 1
        item["boundary_errors_ms"].append(pair["boundary_error_ms"])
    for event in detected:
        event_type = event.get("event_type", "unknown")
        comparison_by_type.setdefault(
            event_type,
            {
                "event_type": event_type,
                "primary_count": 0,
                "reference_count": 0,
                "matched_events": 0,
                "primary_only": 0,
                "reference_only": 0,
                "boundary_errors_ms": [],
            },
        )["primary_count"] += 1
    for event in reference:
        event_type = event.get("event_type", "unknown")
        comparison_by_type.setdefault(
            event_type,
            {
                "event_type": event_type,
                "primary_count": 0,
                "reference_count": 0,
                "matched_events": 0,
                "primary_only": 0,
                "reference_only": 0,
                "boundary_errors_ms": [],
            },
        )["reference_count"] += 1
    for event_index in main_unmatched:
        event_type = detected[event_index].get("event_type", "unknown")
        comparison_by_type[event_type]["primary_only"] += 1
    for event_index in ref_only:
        event_type = reference[event_index].get("event_type", "unknown")
        comparison_by_type[event_type]["reference_only"] += 1
    comparison_groups = []
    for item in comparison_by_type.values():
        errors = item.pop("boundary_errors_ms")
        item["miss_rate"] = round(
            _safe_ratio(item["primary_only"], item["primary_count"]), 5
        )
        item["reference_only_rate"] = round(
            _safe_ratio(item["reference_only"], item["reference_count"]), 5
        )
        item["boundary_median_ms"] = round(float(np.median(errors)), 3) if errors else None
        comparison_groups.append(item)
    threshold_vs_reference = {
        "matched_events": len(main_vs_ref_matched),
        "primary_only": len(main_unmatched),
        "reference_only": len(ref_only),
        "boundary_mean_ms": round(float(np.mean(main_ref_boundaries)), 3)
        if main_ref_boundaries
        else None,
        "boundary_median_ms": round(float(np.median(main_ref_boundaries)), 3)
        if main_ref_boundaries
        else None,
        "boundary_max_ms": round(float(np.max(main_ref_boundaries)), 3)
        if main_ref_boundaries
        else None,
        "start_boundary_median_ms": round(float(np.median(main_ref_start_errors)), 3)
        if main_ref_start_errors
        else None,
        "end_boundary_median_ms": round(float(np.median(main_ref_end_errors)), 3)
        if main_ref_end_errors
        else None,
        "by_event_type": comparison_groups,
        "event_boundary_pairs": boundary_pairs,
        "agreement_ratio": round(
            _safe_ratio(len(main_vs_ref_matched), max(len(detected), len(reference))), 5
        ),
    }

    starts = primary_features["starts"]
    frame_length = int(truth.get("frame_length", 0))
    if frame_length <= 0:
        frame_length = int(
            starts[1] - starts[0]
            if len(starts) > 1
            else truth.get("frame_length", 512)
        )
    frame_count = len(starts)
    truth_frame_active = np.zeros(frame_count, dtype=bool)
    for event in truth_events:
        start, end = _span(event)
        for frame_index, frame_start in enumerate(starts):
            if frame_start + frame_length > start and frame_start < end:
                truth_frame_active[frame_index] = True
    predicted_frame_active = np.asarray(primary_features["timeline_active"], dtype=bool)
    tp = int(np.sum(truth_frame_active & predicted_frame_active))
    fp = int(np.sum(~truth_frame_active & predicted_frame_active))
    fn = int(np.sum(truth_frame_active & ~predicted_frame_active))
    raw_tp = int(np.sum(truth_frame_active & primary_features["active"]))
    raw_fp = int(np.sum(~truth_frame_active & primary_features["active"]))
    raw_fn = int(np.sum(truth_frame_active & ~primary_features["active"]))
    frame_metrics = {
        "frame_count": frame_count,
        "timeline_active": {
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "precision": round(_safe_ratio(tp, tp + fp), 5),
            "recall": round(_safe_ratio(tp, tp + fn), 5),
        },
        "raw_gate_activity": {
            "true_positives": raw_tp,
            "false_positives": raw_fp,
            "false_negatives": raw_fn,
            "precision": round(_safe_ratio(raw_tp, raw_tp + raw_fp), 5),
            "recall": round(_safe_ratio(raw_tp, raw_tp + raw_fn), 5),
        },
    }

    return {
        "noise_tier": tier,
        "truth_event_pairs": truth_event_pairs,
        "unmatched_truth_event_ids": [
            truth_events[index].get("event_id") for index in unmatched_truth
        ],
        "unmatched_detected_event_ids": [
            detected[index].get("detected_id") for index in unmatched_detected
        ],
        "event_groups": groups,
        "reference_truth_groups": ref_groups,
        "threshold_vs_reference": threshold_vs_reference,
        "frame_metrics": frame_metrics,
    }


def aggregate_scenarios(scenario_results: list[dict]) -> dict:
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    boundary_by_key: dict[tuple[str, str], list[float]] = defaultdict(list)
    for scenario in scenario_results:
        for group in scenario["event_groups"]:
            key = (group["event_type"], group["noise_tier"])
            grouped[key].append(group)
            if group["boundary_median_ms"] is not None:
                boundary_by_key[key].append(group["boundary_median_ms"])

    matrix = []
    for (event_type, tier), groups in sorted(grouped.items()):
        truth_count = sum(group["truth_count"] for group in groups)
        detected_count = sum(group["detected_count"] for group in groups)
        tp = sum(group["true_positives"] for group in groups)
        fn = sum(group["false_negatives"] for group in groups)
        fp = sum(group["false_positives"] for group in groups)
        type_correct = sum(group["type_correct"] for group in groups)
        modulation_correct = sum(group["modulation_correct"] for group in groups)
        boundary_values = boundary_by_key[(event_type, tier)]
        matrix.append(
            {
                "event_type": event_type,
                "noise_tier": tier,
                "truth_count": truth_count,
                "detected_count": detected_count,
                "true_positives": tp,
                "false_negatives": fn,
                "false_positives": fp,
                "miss_rate": round(_safe_ratio(fn, truth_count), 5),
                "false_positive_rate": round(_safe_ratio(fp, detected_count), 5),
                "recall": round(_safe_ratio(tp, truth_count), 5),
                "precision": round(
                    _safe_ratio(tp, tp + fp), 5
                ),
                "type_accuracy": round(_safe_ratio(type_correct, tp), 5),
                "modulation_accuracy": round(_safe_ratio(modulation_correct, tp), 5),
                "boundary_median_ms": round(float(np.median(boundary_values)), 3)
                if boundary_values
                else None,
            }
        )

    trusted = []
    by_type: dict[str, list[str]] = defaultdict(list)
    for row in matrix:
        is_trusted = (
            row["truth_count"] > 0
            and row["recall"] >= 0.80
            and row["precision"] >= 0.80
            and row["type_accuracy"] >= 0.75
            and row["modulation_accuracy"] >= 0.75
            and (row["boundary_median_ms"] is None or row["boundary_median_ms"] <= 200.0)
        )
        row["trusted"] = bool(is_trusted)
        if is_trusted:
            by_type[row["event_type"]].append(row["noise_tier"])
            trusted.append({"event_type": row["event_type"], "noise_tier": row["noise_tier"]})

    impact_rows = [row for row in matrix if row["event_type"] == "impact"]
    impact_false_positives = [row for row in impact_rows if row["false_positives"] > 0]
    if impact_false_positives:
        worst = max(
            impact_false_positives,
            key=lambda row: (row["false_positives"], row["false_positive_rate"]),
        )
        impact_fp_concentration = {
            "noise_tier": worst["noise_tier"],
            "false_positives": worst["false_positives"],
            "false_positive_rate": worst["false_positive_rate"],
            "all_tiers": {
                row["noise_tier"]: {
                    "false_positives": row["false_positives"],
                    "false_positive_rate": row["false_positive_rate"],
                }
                for row in impact_rows
            },
        }
    else:
        impact_fp_concentration = {
            "noise_tier": None,
            "false_positives": 0,
            "all_tiers": {
                row["noise_tier"]: {
                    "false_positives": 0,
                    "false_positive_rate": 0.0,
                }
                for row in impact_rows
            },
        }

    return {
        "group_matrix": matrix,
        "trusted_scopes": trusted,
        "trusted_noise_tiers_by_type": {
            event_type: sorted(tiers) for event_type, tiers in sorted(by_type.items())
        },
        "impact_false_positive_concentration": impact_fp_concentration,
    }
