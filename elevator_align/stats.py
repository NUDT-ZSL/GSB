from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Iterable

import numpy as np

from .data import ElevatorDataset


def _percentile(ordered: list[float], quantile: float) -> float:
    if not ordered:
        raise ValueError("cannot compute a percentile of an empty batch")
    position = min(len(ordered) - 1, max(0, int(round(quantile * (len(ordered) - 1))))
)
    return float(ordered[position])


def batch_statistics(
    batch_index: int,
    indices: np.ndarray,
    scores: np.ndarray,
    dataset: ElevatorDataset,
    threshold: float,
    dispatch_capacity: int,
) -> dict[str, Any]:
    ordered_indices = sorted(int(i) for i in indices.tolist())
    ordered_scores = [float(scores[i]) for i in ordered_indices]
    score_sum = math.fsum(ordered_scores)
    count = len(ordered_scores)
    mean = score_sum / count
    std = math.sqrt(math.fsum((value - mean) ** 2 for value in ordered_scores) / count)
    sorted_scores = sorted(ordered_scores)
    high_risk_count = sum(1 for value in ordered_scores if value >= threshold)
    alert_sum = sum(int(dataset.alert_levels[i]) for i in ordered_indices)
    device_count = len({str(dataset.device_ids[i]) for i in ordered_indices})
    first_index = ordered_indices[0]
    last_index = ordered_indices[-1]

    stats = {
        "batch_index": batch_index,
        "batch_id": f"batch-{batch_index:04d}",
        "sample_count": count,
        "active_device_count": device_count,
        "score_sum": score_sum,
        "score_mean": mean,
        "score_std": std,
        "score_min": float(sorted_scores[0]),
        "score_max": float(sorted_scores[-1]),
        "score_p50": _percentile(sorted_scores, 0.50),
        "score_p90": _percentile(sorted_scores, 0.90),
        "normalized_mean": mean / threshold,
        "normalized_std": std / threshold,
        "weighted_alert_mean": alert_sum / count,
        "threshold": float(threshold),
        "high_risk_count": int(high_risk_count),
        "high_risk_ratio": high_risk_count / count,
        "dispatch_capacity": int(dispatch_capacity),
        "threshold_decision": (
            "dispatch_allowed" if high_risk_count <= dispatch_capacity else "manual_review"
        ),
    }
    return {
        "stats": stats,
        "sample_ids": [str(dataset.sample_ids[i]) for i in ordered_indices],
        "device_ids": [str(dataset.device_ids[i]) for i in ordered_indices],
        "site_ids": [str(dataset.site_ids[i]) for i in ordered_indices],
        "device_id": str(dataset.device_ids[first_index]),
        "last_device_id": str(dataset.device_ids[last_index]),
    }


def build_batch_records(
    dataset: ElevatorDataset,
    scores: np.ndarray,
    threshold: float,
    batch_size: int,
    dispatch_capacity_fraction: float = 0.12,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for batch_index, start in enumerate(range(0, dataset.sample_count, batch_size)):
        indices = np.arange(start, min(start + batch_size, dataset.sample_count), dtype=np.int64)
        capacity = max(1, int(math.ceil(indices.size * dispatch_capacity_fraction)))
        records.append(
            batch_statistics(batch_index, indices, scores, dataset, threshold, capacity)
        )
    return records


def _flatten_numeric(value: Any, prefix: str = "") -> dict[str, float]:
    flattened: dict[str, float] = {}
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{prefix}.{key}" if prefix else str(key)
            flattened.update(_flatten_numeric(item, child))
    elif isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(value, bool):
        flattened[prefix] = float(value)
    return flattened


def compare_score_vectors(
    dataset: ElevatorDataset,
    reference_scores: np.ndarray,
    candidate_scores: np.ndarray,
    relative_tolerance: float = 1e-5,
) -> dict[str, Any]:
    if candidate_scores.shape != reference_scores.shape:
        raise ValueError("score vectors have different shapes")
    absolute = np.abs(candidate_scores.astype(np.float64) - reference_scores.astype(np.float64))
    denominator = np.maximum(np.abs(reference_scores.astype(np.float64)), 1e-12)
    relative = absolute / denominator
    matching = relative <= relative_tolerance
    worst_index = int(np.argmax(relative))
    return {
        "sample_count": int(reference_scores.shape[0]),
        "matching_sample_count": int(matching.sum()),
        "matching_sample_ratio": float(matching.mean()),
        "relative_tolerance": relative_tolerance,
        "max_relative_deviation": float(relative[worst_index]),
        "max_relative_sample_id": str(dataset.sample_ids[worst_index]),
        "max_relative_device_id": str(dataset.device_ids[worst_index]),
        "max_absolute_deviation": float(absolute[worst_index]),
        "deviation_sample_count": int((relative > relative_tolerance).sum()),
    }


def compare_batch_records(
    reference_records: list[dict[str, Any]],
    candidate_records: list[dict[str, Any]],
    dataset: ElevatorDataset,
    reference_scores: np.ndarray,
    candidate_scores: np.ndarray,
    tolerance: float = 1e-4,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if len(reference_records) != len(candidate_records):
        raise ValueError("batch counts differ between reference and candidate")

    audit_records: list[dict[str, Any]] = []
    max_locator: dict[str, Any] | None = None
    first_over_tolerance: dict[str, Any] | None = None
    max_batch_deviation = 0.0
    violating_batches = 0

    for reference_record, candidate_record in zip(reference_records, candidate_records):
        batch_index = int(reference_record["stats"]["batch_index"])
        if candidate_record["stats"]["batch_id"] != reference_record["stats"]["batch_id"]:
            raise ValueError("batch identifiers are not aligned")
        reference_flat = _flatten_numeric(reference_record["stats"])
        candidate_flat = _flatten_numeric(candidate_record["stats"])
        field_differences = {
            key: abs(candidate_flat[key] - value)
            for key, value in reference_flat.items()
            if key in candidate_flat
        }
        missing_fields = sorted(set(reference_flat) - set(candidate_flat))
        if missing_fields:
            raise ValueError(f"candidate batch is missing fields: {missing_fields}")
        batch_max = max(field_differences.values(), default=0.0)
        max_batch_deviation = max(max_batch_deviation, batch_max)
        is_violation = batch_max > tolerance
        if is_violation:
            violating_batches += 1

        batch_indices = np.arange(
            batch_index * len(reference_record["sample_ids"]),
            batch_index * len(reference_record["sample_ids"]) + len(reference_record["sample_ids"]),
            dtype=np.int64,
        )
        absolute = np.abs(
            candidate_scores[batch_indices].astype(np.float64)
            - reference_scores[batch_indices].astype(np.float64)
        )
        local_worst = int(np.argmax(absolute)) if absolute.size else 0
        worst_index = int(batch_indices[local_worst])
        if (
            max_locator is None
            or absolute[local_worst] > max_locator["score_absolute_deviation"]
        ):
            worst_field = max(field_differences, key=field_differences.get) if field_differences else ""
            max_locator = {
                "batch_index": batch_index,
                "batch_id": reference_record["stats"]["batch_id"],
                "field": worst_field,
                "field_absolute_deviation": float(field_differences.get(worst_field, 0.0)),
                "sample_id": str(dataset.sample_ids[worst_index]),
                "device_id": str(dataset.device_ids[worst_index]),
                "site_id": str(dataset.site_ids[worst_index]),
                "score_absolute_deviation": float(absolute[local_worst]),
            }
        if is_violation and first_over_tolerance is None:
            worst_local = int(np.argmax(absolute)) if absolute.size else 0
            first_over_tolerance = {
                "batch_index": batch_index,
                "batch_id": reference_record["stats"]["batch_id"],
                "device_id": str(dataset.device_ids[int(batch_indices[worst_local])]),
                "sample_id": str(dataset.sample_ids[int(batch_indices[worst_local])]),
                "site_id": str(dataset.site_ids[int(batch_indices[worst_local])]),
                "max_field_deviation": float(batch_max),
                "first_exceeding_field": max(field_differences, key=field_differences.get),
                "field_absolute_deviation": float(
                    field_differences[max(field_differences, key=field_differences.get)]
                ),
            }

        audit_record = {
            **candidate_record,
            "reference_deviation": {
                "max_absolute": float(batch_max),
                "tolerance": tolerance,
                "within_tolerance": not is_violation,
                "field_absolute": field_differences,
            },
            "reference_threshold_decision": reference_record["stats"]["threshold_decision"],
        }
        audit_records.append(audit_record)

    summary = {
        "batch_count": len(reference_records),
        "tolerance": tolerance,
        "out_of_tolerance_batch_count": violating_batches,
        "max_batch_deviation": float(max_batch_deviation),
        "first_over_tolerance": first_over_tolerance,
        "max_deviation_locator": max_locator,
    }
    return audit_records, summary


def device_threshold_lists(
    dataset: ElevatorDataset,
    scores: np.ndarray,
    thresholds: Iterable[float],
) -> dict[str, list[dict[str, Any]]]:
    device_rows = {
        row["device_id"]: row for row in device_score_summary(dataset, scores)
    }

    result: dict[str, list[dict[str, Any]]] = {}
    for threshold in thresholds:
        selected = [
            {
                "device_id": row["device_id"],
                "site_id": row["site_id"],
                "alert_level": row["alert_level"],
                "max_score": row["max_score"],
            }
            for row in device_rows.values()
            if row["max_score"] >= float(threshold)
        ]
        result[_threshold_key(threshold)] = sorted(selected, key=lambda row: row["device_id"])
    return result


def device_score_summary(
    dataset: ElevatorDataset,
    scores: np.ndarray,
) -> list[dict[str, Any]]:
    grouped: dict[str, list[int]] = defaultdict(list)
    for index, device_id in enumerate(dataset.device_ids.tolist()):
        grouped[str(device_id)].append(index)
    rows: list[dict[str, Any]] = []
    for device_id, indices in sorted(grouped.items()):
        max_index = max(indices, key=lambda index: float(scores[index]))
        rows.append(
            {
                "device_id": device_id,
                "site_id": str(dataset.site_ids[max_index]),
                "alert_level": max(int(dataset.alert_levels[index]) for index in indices),
                "sample_count": len(indices),
                "sample_ids": [str(dataset.sample_ids[index]) for index in sorted(indices)],
                "max_score": float(scores[max_index]),
                "mean_score": float(
                    math.fsum(float(scores[index]) for index in sorted(indices))
                    / len(indices)
                ),
            }
        )
    return rows


def _threshold_key(threshold: float) -> str:
    return f"{float(threshold):.12g}"


def _device_detail_map(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {row["device_id"]: row for row in rows}


def compare_threshold_lists(
    reference_lists: dict[str, list[dict[str, Any]]],
    candidate_lists: dict[str, list[dict[str, Any]]],
    thresholds: list[float],
) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    max_diff = 0
    previous_reference: dict[str, dict[str, Any]] = {}
    previous_candidate: dict[str, dict[str, Any]] = {}
    for threshold in thresholds:
        key = _threshold_key(threshold)
        reference_rows = reference_lists[key]
        candidate_rows = candidate_lists[key]
        reference_map = _device_detail_map(reference_rows)
        candidate_map = _device_detail_map(candidate_rows)
        added_ids = sorted(set(candidate_map) - set(reference_map))
        removed_ids = sorted(set(reference_map) - set(candidate_map))
        difference_count = len(added_ids) + len(removed_ids)
        max_diff = max(max_diff, difference_count)
        entry = {
            "threshold": float(threshold),
            "reference_high_risk_device_count": len(reference_rows),
            "candidate_high_risk_device_count": len(candidate_rows),
            "list_difference_device_count": difference_count,
            "added_devices": [candidate_map[device_id] for device_id in added_ids],
            "removed_devices": [reference_map[device_id] for device_id in removed_ids],
            "candidate_change_from_previous_threshold": {
                "added_device_count": len(set(candidate_map) - set(previous_candidate)),
                "removed_device_count": len(set(previous_candidate) - set(candidate_map)),
                "added_devices": [
                    candidate_map[device_id]
                    for device_id in sorted(set(candidate_map) - set(previous_candidate))
                ],
                "removed_devices": [
                    previous_candidate[device_id]
                    for device_id in sorted(set(previous_candidate) - set(candidate_map))
                ],
            },
            "reference_change_from_previous_threshold": {
                "added_device_count": len(set(reference_map) - set(previous_reference)),
                "removed_device_count": len(set(previous_reference) - set(reference_map)),
            },
        }
        entries.append(entry)
        previous_reference = reference_map
        previous_candidate = candidate_map
    return {
        "threshold_count": len(thresholds),
        "max_list_difference_device_count": max_diff,
        "entries": entries,
    }


def build_score_records(
    dataset: ElevatorDataset,
    scores: np.ndarray,
    batch_size: int,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for index in range(dataset.sample_count):
        records.append(
            {
                "sample_id": str(dataset.sample_ids[index]),
                "device_id": str(dataset.device_ids[index]),
                "site_id": str(dataset.site_ids[index]),
                "alert_level": int(dataset.alert_levels[index]),
                "sequence_length": int(dataset.lengths[index]),
                "padding_length": int(dataset.pad_lengths[index]),
                "global_batch_index": int(index // batch_size),
                "risk_score": float(scores[index]),
            }
        )
    return sorted(records, key=lambda row: row["sample_id"])


def attribution_errors(
    dataset: ElevatorDataset, score_records: Iterable[dict[str, Any]]
) -> dict[str, Any]:
    expected = {
        str(sample_id): (str(device_id), str(site_id), int(alert_level))
        for sample_id, device_id, site_id, alert_level in zip(
            dataset.sample_ids.tolist(),
            dataset.device_ids.tolist(),
            dataset.site_ids.tolist(),
            dataset.alert_levels.tolist(),
            strict=True,
        )
    }
    seen: set[str] = set()
    duplicate_ids: list[str] = []
    missing_ids: list[str] = []
    errors: list[dict[str, Any]] = []
    for row in score_records:
        sample_id = str(row["sample_id"])
        if sample_id in seen:
            duplicate_ids.append(sample_id)
            continue
        seen.add(sample_id)
        if sample_id not in expected:
            errors.append({"sample_id": sample_id, "reason": "unknown sample id"})
            continue
        expected_device, expected_site, expected_alert = expected[sample_id]
        observed = (str(row["device_id"]), str(row["site_id"]), int(row["alert_level"]))
        if observed != (expected_device, expected_site, expected_alert):
            errors.append(
                {
                    "sample_id": sample_id,
                    "expected_device_id": expected_device,
                    "observed_device_id": observed[0],
                    "expected_site_id": expected_site,
                    "observed_site_id": observed[1],
                    "expected_alert_level": expected_alert,
                    "observed_alert_level": observed[2],
                }
            )
    missing_ids = sorted(set(expected) - seen)
    return {
        "checked_sample_count": len(seen),
        "misassigned_sample_count": len(errors),
        "duplicate_sample_count": len(duplicate_ids),
        "missing_sample_count": len(missing_ids),
        "errors": errors,
        "duplicate_sample_ids": duplicate_ids,
        "missing_sample_ids": missing_ids,
    }


def records_by_sample_id(records: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for record in records:
        sample_id = str(record["sample_id"])
        if sample_id in result:
            raise ValueError(f"duplicate score record for {sample_id}")
        result[sample_id] = record
    return result
