"""Resend resolution and deterministic grouped aggregation."""

from __future__ import annotations

from collections import Counter
import math
from typing import Any, Iterable

from .models import MonitoringRecord, QueryRequest
from .partitioning import METRICS, partition_key_for


def _clean_float(value: float | None) -> float | None:
    if value is None:
        return None
    result = round(float(value), 12)
    return 0.0 if result == 0 else result


def resolve_resends(
    records: Iterable[MonitoringRecord],
) -> tuple[list[MonitoringRecord], int]:
    """Apply latest-arrival-wins for records sharing pool and timestamp."""

    by_business_key: dict[tuple[str, int], MonitoringRecord] = {}
    for record in records:
        key = (record.pool_id, record.timestamp)
        current = by_business_key.get(key)
        if current is None or (
            record.arrival_order,
            record.record_id,
        ) > (
            current.arrival_order,
            current.record_id,
        ):
            by_business_key[key] = record
    resolved = sorted(
        by_business_key.values(),
        key=lambda record: (
            record.pool_id,
            record.timestamp,
            record.arrival_order,
            record.record_id,
        ),
    )
    selected_resends = sum(record.resend for record in resolved)
    return resolved, selected_resends


def aggregate_records(
    records: Iterable[MonitoringRecord], query: QueryRequest
) -> list[dict[str, Any]]:
    raw_records = list(records)
    resolved, selected_resends = resolve_resends(raw_records)
    groups: dict[tuple[str, int], list[MonitoringRecord]] = {}
    raw_count_by_group: Counter[tuple[str, int]] = Counter()
    for record in raw_records:
        if not query.contains(record):
            continue
        key = partition_key_for(record, query)
        raw_count_by_group[(key.pool_id, key.window_start)] += 1
    for record in resolved:
        if not query.contains(record):
            continue
        key = partition_key_for(record, query)
        groups.setdefault((key.pool_id, key.window_start), []).append(record)

    selected_resend_by_key: dict[tuple[str, int], int] = {}
    for record in resolved:
        key = (record.pool_id, record.timestamp)
        selected_resend_by_key[key] = 1 if record.resend else 0

    rows: list[dict[str, Any]] = []
    for (pool_id, window_start), group_records in sorted(groups.items()):
        raw_count = raw_count_by_group[(pool_id, window_start)]
        resend_selected = sum(
            selected_resend_by_key.get((record.pool_id, record.timestamp), 0)
            for record in group_records
        )
        metrics: dict[str, dict[str, Any]] = {}
        for metric in METRICS:
            values = [
                float(value)
                for record in group_records
                if (value := getattr(record, metric)) is not None
            ]
            missing = len(group_records) - len(values)
            if values:
                metrics[metric] = {
                    "count": len(values),
                    "missing": missing,
                    "mean": _clean_float(math.fsum(values) / len(values)),
                    "min": _clean_float(min(values)),
                    "max": _clean_float(max(values)),
                    "sum": _clean_float(math.fsum(values)),
                }
            else:
                metrics[metric] = {
                    "count": 0,
                    "missing": missing,
                    "mean": None,
                    "min": None,
                    "max": None,
                    "sum": None,
                }
        rows.append(
            {
                "query_id": query.query_id,
                "pool_id": pool_id,
                "window_start": window_start,
                "window_end": window_start + query.window_seconds,
                "record_count": len(group_records),
                "raw_record_count": raw_count,
                "resend_selected_count": resend_selected,
                "metrics": metrics,
            }
        )
    return rows


def aggregate_key(row: dict[str, Any]) -> tuple[str, str, int]:
    return (row["query_id"], row["pool_id"], int(row["window_start"]))
