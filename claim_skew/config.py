"""Configuration loading and deterministic normalization."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping


class InputError(ValueError):
    """Raised when a required project input cannot be read."""


@dataclass(frozen=True)
class PartitionSpec:
    function: str
    partition_count: int
    record_key_fields: tuple[str, ...]
    case_ranges: tuple[dict[str, Any], ...] = ()

    @property
    def partition_ids(self) -> tuple[str, ...]:
        width = max(2, len(str(max(self.partition_count - 1, 0))))
        return tuple(f"P{index:0{width}d}" for index in range(self.partition_count))

    def with_overrides(self, overrides: Mapping[str, Any]) -> "PartitionSpec":
        merged = {
            "function": self.function,
            "partition_count": self.partition_count,
            "record_key_fields": list(self.record_key_fields),
            "case_ranges": [dict(item) for item in self.case_ranges],
        }
        for key, value in overrides.items():
            if key in merged:
                merged[key] = value
        return normalize_partition_spec(merged, []).spec


@dataclass(frozen=True)
class Settings:
    seed: int
    initial_partitioning: PartitionSpec
    min_partition_records: int
    hot_key_threshold: int
    max_records_per_subpartition: int
    parallel_slots: int
    per_record_ms: float
    base_batch_id: str
    append_batch_ids: tuple[str, ...]
    routing_adjustment: dict[str, Any]
    dispositions: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class NormalizedPartitioning:
    spec: PartitionSpec
    dispositions: tuple[dict[str, Any], ...] = field(default_factory=tuple)


def read_json(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    try:
        with source.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except OSError as exc:
        raise InputError(f"cannot read {source}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"invalid JSON in {source}: {exc}") from exc
    if not isinstance(value, dict):
        raise InputError(f"top-level JSON value in {source} must be an object")
    return value


def load_config(path: str | Path) -> Settings:
    return normalize_config(read_json(path))


def load_manifest(path: str | Path) -> dict[str, Any]:
    manifest = read_json(path)
    records = manifest.get("records")
    if not isinstance(records, list):
        raise InputError("sample manifest must contain a 'records' array")
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise InputError(f"sample record {index} must be an object")
    return manifest


def _positive_int(
    value: Any,
    *,
    field_name: str,
    default: int,
    dispositions: list[dict[str, Any]],
) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        dispositions.append(
            {
                "code": "INVALID_CONFIG_VALUE",
                "field": field_name,
                "declared": value,
                "effective": default,
                "message": "value must be a positive integer; safe fallback applied",
            }
        )
        return default
    return value


def _positive_float(
    value: Any,
    *,
    field_name: str,
    default: float,
    dispositions: list[dict[str, Any]],
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        dispositions.append(
            {
                "code": "INVALID_CONFIG_VALUE",
                "field": field_name,
                "declared": value,
                "effective": default,
                "message": "value must be positive; safe fallback applied",
            }
        )
        return default
    return float(value)


def normalize_partition_spec(
    raw: Any, dispositions: list[dict[str, Any]]
) -> NormalizedPartitioning:
    if not isinstance(raw, dict):
        dispositions.append(
            {
                "code": "INVALID_PARTITIONING",
                "field": "partitioning",
                "declared": raw,
                "effective": "record_key_mod",
                "message": "partitioning must be an object; default declaration applied",
            }
        )
        raw = {}

    function = raw.get("function", "record_key_mod")
    if function not in {"record_key_mod", "case_range"}:
        dispositions.append(
            {
                "code": "UNKNOWN_PARTITION_FUNCTION",
                "field": "partitioning.function",
                "declared": function,
                "effective": "record_key_mod",
                "message": "unknown partition function; record_key_mod applied",
            }
        )
        function = "record_key_mod"

    partition_count = _positive_int(
        raw.get("partition_count", 1),
        field_name="partitioning.partition_count",
        default=1,
        dispositions=dispositions,
    )

    fields_value = raw.get("record_key_fields", ["case_no", "document_type"])
    if (
        not isinstance(fields_value, list)
        or not fields_value
        or any(not isinstance(item, str) or not item for item in fields_value)
    ):
        dispositions.append(
            {
                "code": "INVALID_RECORD_KEY_FIELDS",
                "field": "partitioning.record_key_fields",
                "declared": fields_value,
                "effective": ["case_no", "document_type"],
                "message": "record_key_fields must be a non-empty string array",
            }
        )
        fields_value = ["case_no", "document_type"]

    ranges_value = raw.get("case_ranges", [])
    ranges: list[dict[str, Any]] = []
    if ranges_value is None:
        ranges_value = []
    if not isinstance(ranges_value, list):
        dispositions.append(
            {
                "code": "INVALID_CASE_RANGES",
                "field": "partitioning.case_ranges",
                "declared": ranges_value,
                "effective": [],
                "message": "case_ranges must be an array; ranges will be derived deterministically",
            }
        )
        ranges_value = []
    for index, item in enumerate(ranges_value):
        if not isinstance(item, dict):
            dispositions.append(
                {
                    "code": "INVALID_CASE_RANGE",
                    "field": f"partitioning.case_ranges[{index}]",
                    "declared": item,
                    "effective": None,
                    "message": "range entry ignored because it is not an object",
                }
            )
            continue
        start = item.get("start")
        end = item.get("end")
        if start is not None and not isinstance(start, str):
            dispositions.append(
                {
                    "code": "INVALID_CASE_RANGE_BOUND",
                    "field": f"partitioning.case_ranges[{index}].start",
                    "declared": start,
                    "effective": None,
                    "message": "non-string start bound ignored",
                }
            )
            start = None
        if end is not None and not isinstance(end, str):
            dispositions.append(
                {
                    "code": "INVALID_CASE_RANGE_BOUND",
                    "field": f"partitioning.case_ranges[{index}].end",
                    "declared": end,
                    "effective": None,
                    "message": "non-string end bound ignored",
                }
            )
            end = None
        if start is not None and end is not None and start > end:
            dispositions.append(
                {
                    "code": "INVALID_CASE_RANGE_ORDER",
                    "field": f"partitioning.case_ranges[{index}]",
                    "declared": {"start": start, "end": end},
                    "effective": None,
                    "message": "start is greater than end; range ignored",
                }
            )
            continue
        partition_id = item.get("partition_id", item.get("partition"))
        if partition_id is None:
            partition_id = f"P{index:02d}"
        if not isinstance(partition_id, str):
            dispositions.append(
                {
                    "code": "INVALID_CASE_RANGE_PARTITION",
                    "field": f"partitioning.case_ranges[{index}].partition_id",
                    "declared": partition_id,
                    "effective": f"P{index:02d}",
                    "message": "partition_id must be a string",
                }
            )
            partition_id = f"P{index:02d}"
        ranges.append(
            {
                "partition_id": partition_id,
                "start": start,
                "end": end,
            }
        )

    return NormalizedPartitioning(
        spec=PartitionSpec(
            function=str(function),
            partition_count=partition_count,
            record_key_fields=tuple(fields_value),
            case_ranges=tuple(ranges),
        ),
        dispositions=tuple(dispositions),
    )


def normalize_config(raw: Mapping[str, Any]) -> Settings:
    dispositions: list[dict[str, Any]] = []

    seed = raw.get("seed", 0)
    if isinstance(seed, bool) or not isinstance(seed, int):
        dispositions.append(
            {
                "code": "INVALID_CONFIG_VALUE",
                "field": "seed",
                "declared": seed,
                "effective": 0,
                "message": "seed must be an integer; 0 applied",
            }
        )
        seed = 0

    partitioning_result = normalize_partition_spec(
        raw.get("partitioning", {}), dispositions
    )
    thresholds = raw.get("thresholds", {})
    if not isinstance(thresholds, dict):
        dispositions.append(
            {
                "code": "INVALID_THRESHOLDS",
                "field": "thresholds",
                "declared": thresholds,
                "effective": {},
                "message": "thresholds must be an object; defaults applied",
            }
        )
        thresholds = {}

    min_records = _positive_int(
        thresholds.get("min_partition_records", 1),
        field_name="thresholds.min_partition_records",
        default=1,
        dispositions=dispositions,
    )
    hot_threshold = _positive_int(
        thresholds.get("hot_key_threshold", 1),
        field_name="thresholds.hot_key_threshold",
        default=1,
        dispositions=dispositions,
    )
    max_subpartition_records = _positive_int(
        thresholds.get("max_records_per_subpartition", 1),
        field_name="thresholds.max_records_per_subpartition",
        default=1,
        dispositions=dispositions,
    )

    parallel = raw.get("parallel", {})
    if not isinstance(parallel, dict):
        dispositions.append(
            {
                "code": "INVALID_PARALLEL_CONFIG",
                "field": "parallel",
                "declared": parallel,
                "effective": {},
                "message": "parallel must be an object; defaults applied",
            }
        )
        parallel = {}
    parallel_slots = _positive_int(
        raw.get("parallel_slots", parallel.get("slots", 1)),
        field_name="parallel_slots",
        default=1,
        dispositions=dispositions,
    )
    per_record_ms = _positive_float(
        parallel.get("per_record_ms", 1.0),
        field_name="parallel.per_record_ms",
        default=1.0,
        dispositions=dispositions,
    )

    incremental = raw.get("incremental", {})
    if not isinstance(incremental, dict):
        dispositions.append(
            {
                "code": "INVALID_INCREMENTAL_CONFIG",
                "field": "incremental",
                "declared": incremental,
                "effective": {},
                "message": "incremental must be an object; defaults applied",
            }
        )
        incremental = {}

    base_batch_id = incremental.get("base_batch_id", "base-001")
    if not isinstance(base_batch_id, str) or not base_batch_id:
        dispositions.append(
            {
                "code": "INVALID_BATCH_ID",
                "field": "incremental.base_batch_id",
                "declared": base_batch_id,
                "effective": "base-001",
                "message": "base_batch_id must be a non-empty string",
            }
        )
        base_batch_id = "base-001"
    append_batch_ids = incremental.get("append_batch_ids", ["append-001"])
    if (
        not isinstance(append_batch_ids, list)
        or any(not isinstance(item, str) or not item for item in append_batch_ids)
    ):
        dispositions.append(
            {
                "code": "INVALID_BATCH_IDS",
                "field": "incremental.append_batch_ids",
                "declared": append_batch_ids,
                "effective": ["append-001"],
                "message": "append_batch_ids must be a string array",
            }
        )
        append_batch_ids = ["append-001"]
    routing_adjustment = incremental.get("routing_adjustment", {})
    if not isinstance(routing_adjustment, dict):
        dispositions.append(
            {
                "code": "INVALID_ROUTING_ADJUSTMENT",
                "field": "incremental.routing_adjustment",
                "declared": routing_adjustment,
                "effective": {},
                "message": "routing_adjustment must be an object",
            }
        )
        routing_adjustment = {}

    return Settings(
        seed=seed,
        initial_partitioning=partitioning_result.spec,
        min_partition_records=min_records,
        hot_key_threshold=hot_threshold,
        max_records_per_subpartition=max_subpartition_records,
        parallel_slots=parallel_slots,
        per_record_ms=per_record_ms,
        base_batch_id=base_batch_id,
        append_batch_ids=tuple(append_batch_ids),
        routing_adjustment=dict(routing_adjustment),
        dispositions=partitioning_result.dispositions + tuple(dispositions),
    )


def adjusted_partition_spec(
    settings: Settings, overrides: Mapping[str, Any] | None = None
) -> tuple[PartitionSpec, list[dict[str, Any]]]:
    if overrides is None:
        overrides = settings.routing_adjustment
    raw = {
        "function": settings.initial_partitioning.function,
        "partition_count": settings.initial_partitioning.partition_count,
        "record_key_fields": list(settings.initial_partitioning.record_key_fields),
        "case_ranges": [dict(item) for item in settings.initial_partitioning.case_ranges],
    }
    for key in (
        "function",
        "partition_count",
        "record_key_fields",
        "case_ranges",
    ):
        if key in overrides:
            raw[key] = overrides[key]
    dispositions: list[dict[str, Any]] = []
    normalized = normalize_partition_spec(raw, dispositions)
    return normalized.spec, dispositions
