"""Local aggregation, merge, independent full aggregation, and comparison."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .models import Record
from .partitioning import SourcePartitionState, Unit


GroupKey = tuple[str, str, str]


@dataclass(frozen=True)
class UnitAggregate:
    unit: Unit
    record_count: int
    accepted_record_count: int
    rejected_record_count: int
    groups: Mapping[GroupKey, tuple[int, int]]
    issue_counts: Mapping[str, int]


def group_key(record: Record) -> GroupKey:
    return (
        str(record.insurance_type),
        str(record.institution),
        str(record.document_type),
    )


def _group_rows(groups: Mapping[GroupKey, tuple[int, int]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in sorted(groups):
        amount_cents, document_count = groups[key]
        rows.append(
            {
                "insurance_type": key[0],
                "institution": key[1],
                "document_type": key[2],
                "loss_amount_cents": amount_cents,
                "document_count": document_count,
            }
        )
    return rows


def aggregate_unit(unit: Unit) -> UnitAggregate:
    groups: dict[GroupKey, list[int]] = {}
    issue_counts: dict[str, int] = {}
    accepted = 0
    for record in unit.records:
        if not record.accepted:
            for issue in record.issues:
                issue_counts[issue] = issue_counts.get(issue, 0) + 1
            continue
        accepted += 1
        key = group_key(record)
        if key not in groups:
            groups[key] = [0, 0]
        groups[key][0] += int(record.amount_cents or 0)
        groups[key][1] += 1
    return UnitAggregate(
        unit=unit,
        record_count=len(unit.records),
        accepted_record_count=accepted,
        rejected_record_count=len(unit.records) - accepted,
        groups={key: (value[0], value[1]) for key, value in groups.items()},
        issue_counts=dict(sorted(issue_counts.items())),
    )


def local_aggregates(states: Mapping[str, SourcePartitionState]) -> list[UnitAggregate]:
    aggregate_rows: list[UnitAggregate] = []
    for partition_id in sorted(states):
        for unit in states[partition_id].units:
            aggregate_rows.append(aggregate_unit(unit))
    return aggregate_rows


def local_aggregation_report(
    states: Mapping[str, SourcePartitionState],
    *,
    partition_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    selected = (
        sorted(states)
        if partition_ids is None
        else sorted(set(partition_ids))
    )
    aggregates = [
        aggregate_unit(unit)
        for partition_id in selected
        for unit in states[partition_id].units
    ]
    unit_rows: list[dict[str, Any]] = []
    total_records = 0
    total_accepted = 0
    total_rejected = 0
    for aggregate in aggregates:
        total_records += aggregate.record_count
        total_accepted += aggregate.accepted_record_count
        total_rejected += aggregate.rejected_record_count
        unit_rows.append(
            {
                "sub_partition_id": aggregate.unit.unit_id,
                "source_partition_id": aggregate.unit.source_partition_id,
                "unit_kind": aggregate.unit.kind,
                "salted_key_owner": aggregate.unit.owner_key,
                "salted_key": aggregate.unit.salted_key,
                "record_count": aggregate.record_count,
                "accepted_record_count": aggregate.accepted_record_count,
                "rejected_record_count": aggregate.rejected_record_count,
                "disposition_issue_counts": dict(aggregate.issue_counts),
                "groups": _group_rows(aggregate.groups),
            }
        )
    return {
        "sub_partition_count": len(unit_rows),
        "record_count": total_records,
        "accepted_record_count": total_accepted,
        "rejected_record_count": total_rejected,
        "accepted_plus_rejected_equals_record_count": (
            total_accepted + total_rejected == total_records
        ),
        "sub_partitions": unit_rows,
    }


def merge_groups(aggregates: Iterable[UnitAggregate]) -> dict[GroupKey, tuple[int, int]]:
    merged: dict[GroupKey, list[int]] = {}
    for aggregate in aggregates:
        for key, (amount_cents, document_count) in aggregate.groups.items():
            if key not in merged:
                merged[key] = [0, 0]
            merged[key][0] += amount_cents
            merged[key][1] += document_count
    return {key: (value[0], value[1]) for key, value in merged.items()}


def full_aggregate(records: Iterable[Record]) -> dict[GroupKey, tuple[int, int]]:
    """Independent single-stage aggregate used as the acceptance baseline."""

    groups: dict[GroupKey, list[int]] = {}
    for record in records:
        if not record.accepted:
            continue
        key = group_key(record)
        if key not in groups:
            groups[key] = [0, 0]
        groups[key][0] += int(record.amount_cents or 0)
        groups[key][1] += 1
    return {key: (value[0], value[1]) for key, value in groups.items()}


def compare_groups(
    merged: Mapping[GroupKey, tuple[int, int]],
    baseline: Mapping[GroupKey, tuple[int, int]],
) -> dict[str, Any]:
    all_keys = sorted(set(merged) | set(baseline))
    differences: list[dict[str, Any]] = []
    matched = 0
    for key in all_keys:
        merged_value = merged.get(key)
        baseline_value = baseline.get(key)
        if merged_value == baseline_value:
            matched += 1
            continue
        merged_amount = merged_value[0] if merged_value is not None else 0
        merged_count = merged_value[1] if merged_value is not None else 0
        baseline_amount = baseline_value[0] if baseline_value is not None else 0
        baseline_count = baseline_value[1] if baseline_value is not None else 0
        missing_from: list[str] = []
        if merged_value is None:
            missing_from.append("merged")
        if baseline_value is None:
            missing_from.append("single_stage")
        differences.append(
            {
                "group_key": {
                    "insurance_type": key[0],
                    "institution": key[1],
                    "document_type": key[2],
                },
                "missing_from": missing_from,
                "merged": (
                    {
                        "loss_amount_cents": merged_amount,
                        "document_count": merged_count,
                    }
                    if merged_value is not None
                    else None
                ),
                "single_stage": (
                    {
                        "loss_amount_cents": baseline_amount,
                        "document_count": baseline_count,
                    }
                    if baseline_value is not None
                    else None
                ),
                "loss_amount_cents_delta": merged_amount - baseline_amount,
                "document_count_delta": merged_count - baseline_count,
            }
        )
    return {
        "consistent": not differences,
        "group_count_in_merged": len(merged),
        "group_count_in_single_stage": len(baseline),
        "matched_group_count": matched,
        "difference_count": len(differences),
        "differences": differences,
    }


def public_group_rows(
    groups: Mapping[GroupKey, tuple[int, int]]
) -> list[dict[str, Any]]:
    return _group_rows(groups)
