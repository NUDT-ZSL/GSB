"""Query partitioning and partition feature statistics."""

from __future__ import annotations

from collections import Counter
import math
from statistics import pstdev
from typing import Iterable

from .models import MonitoringRecord, PartitionKey, QueryRequest
from .serialization import serialize_records, sha256_hex


METRICS = ("dissolved_oxygen", "temperature", "ph")


def partition_records(
    records: Iterable[MonitoringRecord], query: QueryRequest
) -> tuple[dict[PartitionKey, list[MonitoringRecord]], list[MonitoringRecord]]:
    assignments: dict[PartitionKey, list[MonitoringRecord]] = {}
    unassigned: list[MonitoringRecord] = []
    for record in records:
        if not query.contains(record):
            unassigned.append(record)
            continue
        key = partition_key_for(record, query)
        assignments.setdefault(key, []).append(record)
    return dict(sorted(assignments.items(), key=lambda item: (item[0].pool_id, item[0].window_start))), unassigned


def partition_key_for(
    record: MonitoringRecord, query: QueryRequest
) -> PartitionKey:
    window_start = (
        (record.timestamp - query.start_ts) // query.window_seconds
    ) * query.window_seconds + query.start_ts
    return PartitionKey(record.pool_id, window_start)


def partition_stats(records: list[MonitoringRecord]) -> dict[str, object]:
    if not records:
        return {
            "record_count": 0,
            "resend_count": 0,
            "duplicate_key_count": 0,
            "duplicate_key_ratio": 0.0,
            "repeated_payload_count": 0,
            "repeated_payload_ratio": 0.0,
            "missing_counts": {metric: 0 for metric in METRICS},
            "metrics": {},
            "serialized_bytes": 0,
            "data_signature": sha256_hex(b""),
        }

    business_keys = [(record.pool_id, record.timestamp) for record in records]
    duplicate_key_count = len(business_keys) - len(set(business_keys))
    payload_keys = [
        (
            record.dissolved_oxygen,
            record.temperature,
            record.ph,
        )
        for record in records
    ]
    repeated_payload_count = sum(
        count - 1 for count in Counter(payload_keys).values() if count > 1
    )
    missing_counts = {
        metric: sum(getattr(record, metric) is None for record in records)
        for metric in METRICS
    }
    metrics: dict[str, dict[str, float | int | None]] = {}
    for metric in METRICS:
        values = [
            float(value)
            for record in records
            if (value := getattr(record, metric)) is not None
        ]
        if not values:
            metrics[metric] = {
                "count": 0,
                "missing": missing_counts[metric],
                "min": None,
                "max": None,
                "mean": None,
                "stddev": None,
                "unique_values": 0,
            }
            continue
        unique_values = len(set(values))
        metrics[metric] = {
            "count": len(values),
            "missing": missing_counts[metric],
            "min": min(values),
            "max": max(values),
            "mean": math.fsum(values) / len(values),
            "stddev": pstdev(values),
            "unique_values": unique_values,
        }

    serialized = serialize_records(records)
    total = len(records)
    return {
        "record_count": total,
        "resend_count": sum(record.resend for record in records),
        "duplicate_key_count": duplicate_key_count,
        "duplicate_key_ratio": duplicate_key_count / total,
        "repeated_payload_count": repeated_payload_count,
        "repeated_payload_ratio": repeated_payload_count / total,
        "missing_counts": missing_counts,
        "metrics": metrics,
        "serialized_bytes": len(serialized),
        "data_signature": sha256_hex(serialized),
    }

