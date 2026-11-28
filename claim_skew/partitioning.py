"""Partition routing, skew assessment, salted splitting, and balance metrics."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .config import PartitionSpec
from .models import Record, is_missing


MISSING_KEY_LABEL = "<MISSING_PARTITION_KEY>"


@dataclass(frozen=True)
class RouteInfo:
    partition_id: str
    record_key: str | None
    fallback_reason: str | None


@dataclass
class PartitionAssignment:
    spec: PartitionSpec
    partition_ids: tuple[str, ...]
    members: dict[str, list[Record]]
    routes: dict[int, RouteInfo]

    @property
    def fallback_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for record in sorted(
            (item for item in self._all_records() if self.routes[item.source_order].fallback_reason),
            key=lambda item: item.source_order,
        ):
            route = self.routes[record.source_order]
            rows.append(
                {
                    "source_order": record.source_order,
                    "record_id": record.display_id,
                    "case_no": record.display_case_no,
                    "partition_id": route.partition_id,
                    "reason": route.fallback_reason,
                }
            )
        return rows

    def _all_records(self) -> Iterable[Record]:
        for partition_id in self.partition_ids:
            yield from self.members.get(partition_id, ())


@dataclass(frozen=True)
class HotKeyPlan:
    key: str
    source_partition_id: str
    record_count: int
    split_count: int
    allocations: tuple[dict[str, Any], ...]
    conservation_ok: bool


@dataclass(frozen=True)
class Unit:
    unit_id: str
    source_partition_id: str
    kind: str
    owner_key: str | None
    salted_key: str | None
    records: tuple[Record, ...]


@dataclass(frozen=True)
class SourcePartitionState:
    partition_id: str
    records: tuple[Record, ...]
    heavy_plans: tuple[HotKeyPlan, ...]
    units: tuple[Unit, ...]


def field_value(record: Record, field: str) -> Any:
    aliases = {
        "case_id": "case_no",
        "claim_no": "case_no",
        "claim_case_no": "case_no",
        "document_kind": "document_type",
        "product_type": "insurance_type",
        "organization": "institution",
    }
    canonical = aliases.get(field, field)
    if hasattr(record, canonical):
        return getattr(record, canonical)
    return record.raw.get(canonical)


def partition_key(record: Record, fields: Sequence[str]) -> str | None:
    values: list[str] = []
    for field in fields:
        value = field_value(record, field)
        if is_missing(value):
            return None
        values.append(str(value))
    return "|".join(values)


def _derived_case_ranges(
    records: Sequence[Record], partition_ids: tuple[str, ...]
) -> list[dict[str, Any]]:
    cases = sorted(
        {
            str(record.case_no)
            for record in records
            if not is_missing(record.case_no)
        }
    )
    if not cases:
        return []
    ranges: list[dict[str, Any]] = []
    for index, partition_id in enumerate(partition_ids):
        start_index = index * len(cases) // len(partition_ids)
        end_index = (index + 1) * len(cases) // len(partition_ids)
        if start_index == end_index:
            continue
        ranges.append(
            {
                "partition_id": partition_id,
                "start": cases[start_index],
                "end": cases[end_index - 1],
            }
        )
    return ranges


def assign_initial_partitions(
    records: Sequence[Record], spec: PartitionSpec
) -> PartitionAssignment:
    partition_ids = spec.partition_ids
    members: dict[str, list[Record]] = {partition_id: [] for partition_id in partition_ids}
    routes: dict[int, RouteInfo] = {}
    fallback_partition = partition_ids[-1]

    ranges = [dict(item) for item in spec.case_ranges]
    if spec.function == "case_range" and not ranges:
        ranges = _derived_case_ranges(records, partition_ids)
    declared_ids = set(partition_ids)

    for record in records:
        key = partition_key(record, spec.record_key_fields)
        fallback_reason: str | None = None
        if key is None:
            partition_id = fallback_partition
            fallback_reason = "MISSING_PARTITION_KEY"
        elif spec.function == "record_key_mod":
            digest = hashlib.sha256(key.encode("utf-8")).digest()
            value = int.from_bytes(digest[:8], "big", signed=False)
            partition_id = partition_ids[value % spec.partition_count]
        else:
            case_no = str(record.case_no)
            partition_id = ""
            for range_item in ranges:
                start = range_item.get("start")
                end = range_item.get("end")
                if start is not None and case_no < str(start):
                    continue
                if end is not None and case_no > str(end):
                    continue
                candidate = str(range_item.get("partition_id", fallback_partition))
                if candidate not in declared_ids:
                    continue
                partition_id = candidate
                break
            if not partition_id:
                partition_id = fallback_partition
                fallback_reason = "CASE_OUTSIDE_DECLARED_RANGES"

        members[partition_id].append(record)
        routes[record.source_order] = RouteInfo(
            partition_id=partition_id,
            record_key=key,
            fallback_reason=fallback_reason,
        )

    for partition_id in partition_ids:
        members[partition_id].sort(key=lambda item: item.source_order)
    return PartitionAssignment(
        spec=spec,
        partition_ids=partition_ids,
        members=members,
        routes=routes,
    )


def _ratio(value: int, mean: float) -> float:
    if mean <= 0:
        return 0.0
    return round(value / mean, 6)


def assess_skew(
    assignment: PartitionAssignment,
    *,
    hot_key_threshold: int,
    min_partition_records: int,
) -> dict[str, Any]:
    total = sum(len(assignment.members[pid]) for pid in assignment.partition_ids)
    partition_count = len(assignment.partition_ids)
    mean = total / partition_count if partition_count else 0.0
    partition_rows: list[dict[str, Any]] = []
    heavy_keys: list[dict[str, Any]] = []
    under_min: list[str] = []
    under_min_details: list[dict[str, Any]] = []

    for partition_id in assignment.partition_ids:
        records = assignment.members.get(partition_id, [])
        key_counts: dict[str, int] = {}
        for record in records:
            key = partition_key(record, assignment.spec.record_key_fields)
            display_key = key if key is not None else MISSING_KEY_LABEL
            key_counts[display_key] = key_counts.get(display_key, 0) + 1
        frequencies = [
            {"partition_key": key, "record_count": count}
            for key, count in sorted(
                key_counts.items(), key=lambda item: (-item[1], item[0])
            )
        ]
        for key, count in key_counts.items():
            if key != MISSING_KEY_LABEL and count >= hot_key_threshold:
                heavy_keys.append(
                    {
                        "partition_key": key,
                        "source_partition_id": partition_id,
                        "record_count": count,
                        "threshold": hot_key_threshold,
                    }
                )
        if len(records) < min_partition_records:
            under_min.append(partition_id)
            under_min_details.append(
                {
                    "partition_id": partition_id,
                    "record_count": len(records),
                    "minimum": min_partition_records,
                    "shortfall": min_partition_records - len(records),
                    "disposition": "UNDER_MIN_RECORDS_RETAINED",
                }
            )
        partition_rows.append(
            {
                "partition_id": partition_id,
                "record_count": len(records),
                "record_count_to_mean_ratio": _ratio(len(records), mean),
                "key_frequency": frequencies,
            }
        )

    max_records = max(
        (len(assignment.members[pid]) for pid in assignment.partition_ids),
        default=0,
    )
    heavy_keys.sort(
        key=lambda item: (
            -item["record_count"],
            item["partition_key"],
            item["source_partition_id"],
        )
    )
    return {
        "partition_function": assignment.spec.function,
        "record_key_fields": list(assignment.spec.record_key_fields),
        "partition_count": partition_count,
        "total_record_count": total,
        "mean_record_count": round(mean, 6),
        "max_record_count": max_records,
        "max_record_count_to_mean_ratio": _ratio(max_records, mean),
        "hot_key_threshold": hot_key_threshold,
        "hot_key_threshold_semantics": "partition-local key count >= threshold",
        "min_partition_records": min_partition_records,
        "under_min_partitions": under_min,
        "under_min_partition_details": under_min_details,
        "heavy_keys": heavy_keys,
        "skew_detected": bool(heavy_keys),
        "partitions": partition_rows,
        "routing_fallbacks": assignment.fallback_rows,
    }


def recommended_split_count(
    record_count: int,
    *,
    total_record_count: int,
    parallel_slots: int,
    max_records_per_subpartition: int,
) -> int:
    if record_count <= 0:
        return 0
    slot_target = max(1, math.ceil(total_record_count / max(1, parallel_slots)))
    by_cap = math.ceil(record_count / max(1, max_records_per_subpartition))
    by_slot_target = math.ceil(record_count / slot_target)
    return max(2, by_cap, by_slot_target)


def capacity_split_count(
    record_count: int, max_records_per_subpartition: int
) -> int:
    if record_count <= 0:
        return 0
    return max(
        2,
        math.ceil(record_count / max(1, max_records_per_subpartition)),
    )


def _make_plans_and_units(
    partition_id: str,
    records: Sequence[Record],
    *,
    hot_key_threshold: int,
    max_records_per_subpartition: int,
    key_fields: Sequence[str],
) -> tuple[tuple[HotKeyPlan, ...], tuple[Unit, ...]]:
    ordered = sorted(records, key=lambda item: item.source_order)
    by_key: dict[str, list[Record]] = {}
    non_hot: list[Record] = []

    for record in ordered:
        key = partition_key(record, key_fields)
        if key is None:
            non_hot.append(record)
            continue
        if key not in by_key:
            by_key[key] = []
        by_key[key].append(record)

    hot_keys = sorted(
        (
            key
            for key, grouped in by_key.items()
            if len(grouped) >= hot_key_threshold
        ),
        key=lambda key: (-len(by_key[key]), key),
    )
    hot_key_set = set(hot_keys)
    for key, grouped in by_key.items():
        if key not in hot_key_set:
            non_hot.extend(grouped)
    non_hot.sort(key=lambda item: item.source_order)

    plans: list[HotKeyPlan] = []
    units: list[Unit] = []
    if not ordered:
        return (), (
            Unit(
                unit_id=partition_id,
                source_partition_id=partition_id,
                kind="EMPTY",
                owner_key=None,
                salted_key=None,
                records=(),
            ),
        )

    if hot_keys:
        if non_hot:
            units.append(
                Unit(
                    unit_id=f"{partition_id}::BASE",
                    source_partition_id=partition_id,
                    kind="BASE",
                    owner_key=None,
                    salted_key=None,
                    records=tuple(non_hot),
                )
            )
    else:
        units.append(
            Unit(
                unit_id=partition_id,
                source_partition_id=partition_id,
                kind="ORIGINAL",
                owner_key=None,
                salted_key=None,
                records=tuple(ordered),
            )
        )

    for hot_index, key in enumerate(hot_keys):
        grouped = sorted(by_key[key], key=lambda item: item.source_order)
        split_count = capacity_split_count(
            len(grouped), max_records_per_subpartition
        )
        buckets: list[list[Record]] = [[] for _ in range(split_count)]
        loads = [0] * split_count
        for record in grouped:
            bucket_index = min(range(split_count), key=lambda index: (loads[index], index))
            buckets[bucket_index].append(record)
            loads[bucket_index] += 1

        allocations: list[dict[str, Any]] = []
        for salt_index, bucket in enumerate(buckets):
            salted_key = f"{key}#salt-{salt_index:02d}"
            unit_id = f"{partition_id}::H{hot_index:02d}-S{salt_index:02d}"
            allocations.append(
                {
                    "salted_key": salted_key,
                    "sub_partition_id": unit_id,
                    "record_count": len(bucket),
                    "record_ids": [record.display_id for record in bucket],
                }
            )
            units.append(
                Unit(
                    unit_id=unit_id,
                    source_partition_id=partition_id,
                    kind="SALTED",
                    owner_key=key,
                    salted_key=salted_key,
                    records=tuple(bucket),
                )
            )

        allocated_count = sum(item["record_count"] for item in allocations)
        plans.append(
            HotKeyPlan(
                key=key,
                source_partition_id=partition_id,
                record_count=len(grouped),
                split_count=split_count,
                allocations=tuple(allocations),
                conservation_ok=allocated_count == len(grouped),
            )
        )

    return tuple(plans), tuple(units)


def build_source_state(
    partition_id: str,
    records: Sequence[Record],
    *,
    hot_key_threshold: int,
    max_records_per_subpartition: int,
    key_fields: Sequence[str],
) -> SourcePartitionState:
    plans, units = _make_plans_and_units(
        partition_id,
        records,
        hot_key_threshold=hot_key_threshold,
        max_records_per_subpartition=max_records_per_subpartition,
        key_fields=key_fields,
    )
    return SourcePartitionState(
        partition_id=partition_id,
        records=tuple(sorted(records, key=lambda item: item.source_order)),
        heavy_plans=plans,
        units=units,
    )


def build_states(
    assignment: PartitionAssignment,
    *,
    hot_key_threshold: int,
    max_records_per_subpartition: int,
) -> dict[str, SourcePartitionState]:
    return {
        partition_id: build_source_state(
            partition_id,
            assignment.members.get(partition_id, []),
            hot_key_threshold=hot_key_threshold,
            max_records_per_subpartition=max_records_per_subpartition,
            key_fields=assignment.spec.record_key_fields,
        )
        for partition_id in assignment.partition_ids
    }


def split_plan_report(
    states: Mapping[str, SourcePartitionState],
    *,
    input_record_count: int,
    max_records_per_subpartition: int,
) -> dict[str, Any]:
    plan_rows: list[dict[str, Any]] = []
    unit_count = 0
    allocated_count = 0
    allocated_orders: list[int] = []
    per_key_conservation = True
    cap_ok = True
    for partition_id in sorted(states):
        state = states[partition_id]
        for plan in state.heavy_plans:
            per_key_conservation = per_key_conservation and plan.conservation_ok
            cap_ok = cap_ok and all(
                allocation["record_count"] <= max_records_per_subpartition
                for allocation in plan.allocations
            )
            plan_rows.append(
                {
                    "partition_key": plan.key,
                    "source_partition_id": plan.source_partition_id,
                    "record_count": plan.record_count,
                    "split_count": plan.split_count,
                    "salted_key_assignments": [
                        dict(item) for item in plan.allocations
                    ],
                    "conservation": {
                        "source_record_count": plan.record_count,
                        "allocated_record_count": sum(
                            item["record_count"] for item in plan.allocations
                        ),
                        "valid": plan.conservation_ok,
                    },
                }
            )
        for unit in state.units:
            unit_count += 1
            allocated_count += len(unit.records)
            allocated_orders.extend(record.source_order for record in unit.records)

    unique_orders = set(allocated_orders)
    global_conservation = (
        allocated_count == input_record_count
        and len(allocated_orders) == input_record_count
        and len(unique_orders) == input_record_count
    )
    return {
        "hot_key_count": len(plan_rows),
        "max_records_per_subpartition": max_records_per_subpartition,
        "hot_keys": plan_rows,
        "final_sub_partition_count": unit_count,
        "conservation": {
            "input_record_count": input_record_count,
            "allocated_record_count": allocated_count,
            "unique_allocated_record_count": len(unique_orders),
            "per_hot_key_valid": per_key_conservation,
            "subpartition_capacity_respected": cap_ok,
            "valid": (
                global_conservation
                and per_key_conservation
                and cap_ok
            ),
        },
    }


def evaluate_balance(
    states: Mapping[str, SourcePartitionState],
    *,
    total_record_count: int,
    parallel_slots: int,
    per_record_ms: float,
    max_records_per_subpartition: int,
) -> dict[str, Any]:
    before_counts = [len(state.records) for _, state in sorted(states.items())]
    after_units = [
        unit
        for _, state in sorted(states.items())
        for unit in state.units
    ]
    after_counts = [len(unit.records) for unit in after_units]

    def summarize(counts: Sequence[int]) -> dict[str, Any]:
        partition_count = len(counts)
        active_mean = (
            total_record_count / partition_count if partition_count else 0.0
        )
        slot_mean = total_record_count / max(1, parallel_slots)
        max_records = max(counts, default=0)
        waves = (
            math.ceil(partition_count / parallel_slots)
            if partition_count and parallel_slots
            else 0
        )
        slot_count = min(max(1, parallel_slots), max(1, len(counts)))
        slot_loads = [0] * slot_count
        for count in sorted(counts, reverse=True):
            slot_index = min(
                range(len(slot_loads)), key=lambda index: (slot_loads[index], index)
            )
            slot_loads[slot_index] += count
        tail_record_count = max(slot_loads, default=0)
        tail_ms = round(tail_record_count * per_record_ms, 6)
        return {
            "partition_count": partition_count,
            "total_record_count": total_record_count,
            "mean_record_count": round(slot_mean, 6),
            "mean_record_count_basis": (
                "total_record_count / parallel_slots"
            ),
            "active_partition_mean_record_count": round(active_mean, 6),
            "max_record_count": max_records,
            "max_record_count_to_mean_ratio": _ratio(
                max_records, slot_mean
            ),
            "max_record_count_to_active_partition_mean_ratio": _ratio(
                max_records, active_mean
            ),
            "estimated_waves": waves,
            "estimated_tail_slot_record_count": tail_record_count,
            "tail_latency_estimate_ms": tail_ms,
        }

    before = summarize(before_counts)
    after = summarize(after_counts)
    recommendations: list[dict[str, Any]] = []
    for partition_id in sorted(states):
        for plan in states[partition_id].heavy_plans:
            recommended = recommended_split_count(
                plan.record_count,
                total_record_count=total_record_count,
                parallel_slots=parallel_slots,
                max_records_per_subpartition=max_records_per_subpartition,
            )
            recommendations.append(
                {
                    "partition_key": plan.key,
                    "source_partition_id": partition_id,
                    "record_count": plan.record_count,
                    "recommended_split_count": recommended,
                }
            )
    recommendations.sort(
        key=lambda item: (
            -item["record_count"],
            item["partition_key"],
            item["source_partition_id"],
        )
    )
    before_ratio = before["max_record_count_to_mean_ratio"]
    after_ratio = after["max_record_count_to_mean_ratio"]
    return {
        "parallel_slots": parallel_slots,
        "per_record_ms": per_record_ms,
        "capacity_target_records": min(
            max_records_per_subpartition,
            max(1, math.ceil(total_record_count / parallel_slots)),
        ),
        "before": before,
        "after": after,
        "ratio_strictly_improved": after_ratio < before_ratio,
        "tail_latency_reduced": (
            after["tail_latency_estimate_ms"] < before["tail_latency_estimate_ms"]
        ),
        "recommended_split_counts": recommendations,
        "tail_latency_method": (
            "deterministic LPT assignment of partition record counts to "
            "parallel_slots; max slot load * per_record_ms"
        ),
    }
