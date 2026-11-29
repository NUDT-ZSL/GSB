from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from .io_utils import format_timestamp, parse_timestamp, to_float


def node_key(row: dict[str, Any]) -> str:
    return f"{row.get('waybill_no', '')}#{int(row.get('node_seq', 0)):03d}"


def prepare_dispatch_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    for row in rows:
        enriched = dict(row)
        enriched["_node_key"] = node_key(row)
        enriched["_dispatch_time"] = parse_timestamp(row["dispatch_time"])
        enriched["_actual_mileage"] = to_float(row.get("actual_mileage"))
        prepared.append(enriched)
    return prepared


def prepare_path_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    for row in rows:
        enriched = dict(row)
        enriched["_node_key"] = node_key(row)
        enriched["_arrival_time"] = parse_timestamp(row["arrival_time"])
        enriched["_departure_time"] = parse_timestamp(row["departure_time"])
        retention = (enriched["_departure_time"] - enriched["_arrival_time"]).total_seconds() / 60
        enriched["_retention_minutes"] = max(0.0, retention)
        prepared.append(enriched)
    return prepared


def _dispatch_signature(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        row.get("center_code", ""),
        row.get("route_id", ""),
        format_timestamp(row["_dispatch_time"]),
        round(row["_actual_mileage"], 6),
        row.get("delivery_status", ""),
    )


def _path_signature(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        row.get("center_code", ""),
        row.get("route_id", ""),
        format_timestamp(row["_arrival_time"]),
        format_timestamp(row["_departure_time"]),
        row.get("node_status", ""),
        str(row.get("valid_node", "")).lower(),
    )


def _deduplicate(
    rows: list[dict[str, Any]],
    source_table: str,
    sort_key,
    signature,
    reference,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        buckets[row["_node_key"]].append(row)

    kept: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    exact_duplicates_removed = 0
    conflicting_duplicates_removed = 0
    for key in sorted(buckets):
        bucket = sorted(buckets[key], key=sort_key)
        chosen = bucket[0]
        kept.append(chosen)
        if len(bucket) == 1:
            continue
        signatures = {signature(row) for row in bucket}
        conflict_type = "duplicate_conflict" if len(signatures) > 1 else "exact_duplicate"
        if conflict_type == "duplicate_conflict":
            conflicting_duplicates_removed += len(bucket) - 1
        else:
            exact_duplicates_removed += len(bucket) - 1
        for rejected in bucket[1:]:
            conflicts.append(
                {
                    "conflict_type": conflict_type,
                    "source_table": source_table,
                    "waybill_node_key": key,
                    "kept_ref": reference(chosen),
                    "rejected_ref": reference(rejected),
                    "reason": (
                        "non_identical_duplicate_values"
                        if conflict_type == "duplicate_conflict"
                        else "identical_duplicate_additional_delivery"
                    ),
                    "kept_values": str(signature(chosen)),
                    "rejected_values": str(signature(rejected)),
                    "resolution": "keep_earliest_deterministic_row",
                }
            )
    kept.sort(key=lambda row: row["_node_key"])
    return kept, conflicts, {
        "input_rows": len(rows),
        "kept_rows": len(kept),
        "exact_duplicates_removed": exact_duplicates_removed,
        "conflicting_duplicates_removed": conflicting_duplicates_removed,
    }


def deduplicate_records(
    dispatch_rows: list[dict[str, Any]],
    path_rows: list[dict[str, Any]],
    timestamp_alignment_tolerance_minutes: int = 180,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    dict[str, Any],
]:
    dispatch_rows = prepare_dispatch_rows(dispatch_rows)
    path_rows = prepare_path_rows(path_rows)
    kept_dispatch, dispatch_conflicts, dispatch_summary = _deduplicate(
        dispatch_rows,
        "dispatch_records",
        lambda row: (row["_dispatch_time"], row.get("dispatch_id", "")),
        _dispatch_signature,
        lambda row: row.get("dispatch_id", ""),
    )
    kept_path, path_conflicts, path_summary = _deduplicate(
        path_rows,
        "waybill_paths",
        lambda row: (
            row["_arrival_time"],
            row["_departure_time"],
            row.get("source_system", ""),
        ),
        _path_signature,
        lambda row: f"{row['_node_key']}@{row.get('source_system', '')}",
    )

    path_by_key = {row["_node_key"]: row for row in kept_path}
    misalignments: list[dict[str, Any]] = []
    tolerance = timedelta(minutes=timestamp_alignment_tolerance_minutes)
    for dispatch in kept_dispatch:
        path = path_by_key.get(dispatch["_node_key"])
        if not path:
            continue
        delta = abs(dispatch["_dispatch_time"] - path["_departure_time"])
        if delta > tolerance:
            misalignments.append(
                {
                    "conflict_type": "timestamp_misalignment",
                    "source_table": "dispatch_records+waybill_paths",
                    "waybill_node_key": dispatch["_node_key"],
                    "kept_ref": dispatch.get("dispatch_id", ""),
                    "rejected_ref": "",
                    "reason": f"dispatch_time_vs_path_departure_exceeds_{timestamp_alignment_tolerance_minutes}_minutes",
                    "kept_values": format_timestamp(dispatch["_dispatch_time"]),
                    "rejected_values": format_timestamp(path["_departure_time"]),
                    "resolution": "retain_once_and_compute_retention_from_path_clocks",
                }
            )

    summary = {
        "dispatch": dispatch_summary,
        "path": path_summary,
        "timestamp_misalignments": len(misalignments),
        "timestamp_alignment_tolerance_minutes": timestamp_alignment_tolerance_minutes,
        "dedup_key_rule": "waybill_no + node_seq; timestamps never participate in the key",
        "retention_source_after_conflict": "waybill_paths.departure_time - waybill_paths.arrival_time",
    }
    return kept_dispatch, kept_path, dispatch_conflicts + path_conflicts + misalignments, summary
