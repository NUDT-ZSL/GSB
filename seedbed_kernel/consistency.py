"""Compressed-vs-reference aggregation consistency checks."""

from __future__ import annotations

from typing import Any

from .aggregation import aggregate_key
from .partitioning import METRICS


_NUMERIC_FIELDS = ("mean", "min", "max", "sum")
_COUNT_FIELDS = ("count", "missing")


def check_consistency(
    compressed_rows: list[dict[str, Any]],
    reference_rows: list[dict[str, Any]],
    query_id: str,
    *,
    abs_tolerance: float = 1e-9,
    rel_tolerance: float = 1e-12,
) -> dict[str, Any]:
    compressed_by_key = {aggregate_key(row): row for row in compressed_rows}
    reference_by_key = {aggregate_key(row): row for row in reference_rows}
    all_keys = sorted(set(compressed_by_key) | set(reference_by_key))
    mismatches: list[dict[str, Any]] = []
    fields_checked = 0

    for group_key in all_keys:
        source_partition = f"{group_key[1]}@{group_key[2]}"
        compressed = compressed_by_key.get(group_key)
        reference = reference_by_key.get(group_key)
        if compressed is None or reference is None:
            mismatches.append(
                {
                    "group_key": {
                        "query_id": group_key[0],
                        "pool_id": group_key[1],
                        "window_start": group_key[2],
                    },
                    "field": "group_presence",
                    "compressed": compressed is not None,
                    "reference": reference is not None,
                    "source_partitions": [source_partition],
                }
            )
            continue

        for field in ("record_count", "raw_record_count", "resend_selected_count"):
            fields_checked += 1
            if compressed.get(field) != reference.get(field):
                mismatches.append(
                    _mismatch(
                        group_key,
                        source_partition,
                        field,
                        compressed.get(field),
                        reference.get(field),
                    )
                )
        for metric in METRICS:
            compressed_metric = compressed["metrics"][metric]
            reference_metric = reference["metrics"][metric]
            for field in _COUNT_FIELDS:
                fields_checked += 1
                if compressed_metric.get(field) != reference_metric.get(field):
                    mismatches.append(
                        _mismatch(
                            group_key,
                            source_partition,
                            f"{metric}.{field}",
                            compressed_metric.get(field),
                            reference_metric.get(field),
                        )
                    )
            for field in _NUMERIC_FIELDS:
                fields_checked += 1
                left = compressed_metric.get(field)
                right = reference_metric.get(field)
                if left is None and right is None:
                    continue
                if left is None or right is None:
                    mismatches.append(
                        _mismatch(
                            group_key,
                            source_partition,
                            f"{metric}.{field}",
                            left,
                            right,
                        )
                    )
                    continue
                difference = float(left) - float(right)
                allowed = abs_tolerance + rel_tolerance * max(
                    abs(float(left)), abs(float(right))
                )
                if abs(difference) > allowed:
                    mismatch = _mismatch(
                        group_key,
                        source_partition,
                        f"{metric}.{field}",
                        left,
                        right,
                    )
                    mismatch["absolute_delta"] = difference
                    mismatch["relative_delta"] = (
                        difference / abs(float(right)) if right else None
                    )
                    mismatches.append(mismatch)

    return {
        "query_id": query_id,
        "passed": not mismatches,
        "groups_expected": len(reference_by_key),
        "groups_actual": len(compressed_by_key),
        "group_rows_checked": len(all_keys),
        "fields_checked": fields_checked,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "tolerance": {
            "absolute": abs_tolerance,
            "relative": rel_tolerance,
        },
    }


def _mismatch(
    group_key: tuple[str, str, int],
    source_partition: str,
    field: str,
    compressed: Any,
    reference: Any,
) -> dict[str, Any]:
    return {
        "group_key": {
            "query_id": group_key[0],
            "pool_id": group_key[1],
            "window_start": group_key[2],
        },
        "field": field,
        "compressed": compressed,
        "reference": reference,
        "source_partitions": [source_partition],
    }
