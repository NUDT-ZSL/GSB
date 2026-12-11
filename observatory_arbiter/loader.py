"""Input loading and normalisation.

The public format is documented in README.md.  Real operational dumps tend to
grow aliases over time, so the loader intentionally accepts the common names
for each field while keeping one canonical internal representation.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml

from .models import (
    ZERO,
    Amount,
    Loan,
    NamespaceSpec,
    PlatformSpec,
    RecordEvent,
    Request,
    Workload,
)


class InputError(ValueError):
    """Raised when an input file cannot be interpreted safely."""


_MISSING = object()


def _pick(mapping: Mapping[str, Any], *names: str, default: Any = _MISSING) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    if default is _MISSING:
        raise KeyError(names[0])
    return default


def _as_mapping(value: Any, what: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise InputError(f"{what} must be an object/mapping")
    return value


_INT_PATTERN = re.compile(r"^[+-]?\d+(?:\.0+)?$")


def parse_int(value: Any, field_name: str, default: Any = _MISSING) -> int:
    if value is None:
        if default is _MISSING:
            raise InputError(f"missing integer field {field_name!r}")
        return int(default)
    if isinstance(value, bool):
        raise InputError(f"{field_name!r} must be an integer, not a boolean")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not value.is_integer():
            raise InputError(f"{field_name!r} must be an integer, got {value!r}")
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if _INT_PATTERN.match(text):
            return int(float(text))
        # Quantised declarations occasionally carry the unit in the same
        # scalar.  Accept only a leading integer so "16 cores" is safe.
        match = re.match(r"^([+-]?\d+(?:\.0+)?)\s*\S+$", text)
        if match:
            return int(float(match.group(1)))
    raise InputError(f"{field_name!r} must be an integer, got {value!r}")


def _parse_bool(value: Any, field_name: str, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and int(value) in (0, 1):
        return bool(int(value))
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "y", "on", "peak", "high"}:
            return True
        if lowered in {"0", "false", "no", "n", "off", "offpeak", "low"}:
            return False
    raise InputError(f"{field_name!r} must be a boolean, got {value!r}")


def _scale_from_name(name: str, value: Any, field_name: str) -> int:
    """Parse a quantity, including common binary/scientific suffixes."""

    if isinstance(value, str):
        text = value.strip()
        match = re.match(
            r"^([+-]?\d+(?:\.\d+)?)\s*(Ki|Mi|Gi|Ti|K|M|G|T)?(?:B)?$",
            text,
            flags=re.IGNORECASE,
        )
        if match:
            number = float(match.group(1))
            suffix = (match.group(2) or "").upper()
            factors = {
                "": 1,
                "K": 1024,
                "M": 1024**2,
                "G": 1024**3,
                "T": 1024**4,
            }
            result = number * factors[suffix]
            if not result.is_integer():
                raise InputError(
                    f"{field_name!r} is not an integer after unit expansion: {value!r}"
                )
            return int(result)
    return parse_int(value, field_name)


def _first_quantity(mapping: Mapping[str, Any], names: Sequence[str]) -> Any:
    return _pick(mapping, *names, default=None)


def extract_amount(
    value: Mapping[str, Any],
    *,
    default: Amount | None = None,
    nested_names: Sequence[str] = (
        "resources",
        "resource",
        "demand",
        "requested",
        "request",
        "amount",
        "quota",
        "allocation",
    ),
) -> Amount:
    """Extract CPU and memory from a flat or nested record."""

    default = ZERO if default is None else default
    source: Mapping[str, Any] = value
    nested = _pick(value, *nested_names, default=None)
    if isinstance(nested, Mapping):
        merged = dict(value)
        merged.update(nested)
        source = merged
    elif nested is not None and not isinstance(nested, (str, int, float)):
        raise InputError("resource amount must be an object")

    cpu_value = _first_quantity(
        source,
        (
            "cpu",
            "cores",
            "cpu_cores",
            "cpu_count",
            "cpu_request",
            "requested_cpu",
            "cpu_units",
            "cpu_required",
            "required_cpu",
            "borrow_cpu",
            "cpu_amount",
            "amount_cpu",
            "cpu_capacity",
            "total_cpu",
            "cpu_total",
            "allocatable_cpu",
            "cpu_allocatable",
            "cpu_requested",
        ),
    )
    mem_value = _first_quantity(
        source,
        (
            "memory",
            "mem",
            "ram",
            "memory_mb",
            "memory_mib",
            "mem_mb",
            "memory_request",
            "requested_memory",
            "memory_units",
            "memory_required",
            "required_memory",
            "borrow_memory",
            "memory_amount",
            "amount_memory",
            "memory_capacity",
            "total_memory",
            "memory_total",
            "allocatable_memory",
            "memory_allocatable",
            "memory_requested",
        ),
    )

    if cpu_value is None and mem_value is None:
        # A scalar "amount" is interpreted as a CPU amount.  Callers that mean
        # both dimensions should use an object.
        scalar = _pick(value, "amount", "quota", default=None)
        if scalar is not None and not isinstance(scalar, Mapping):
            cpu_value = scalar
    cpu = (
        default.cpu
        if cpu_value is None
        else _scale_from_name("cpu", cpu_value, "cpu")
    )
    memory = (
        default.memory
        if mem_value is None
        else _scale_from_name("memory", mem_value, "memory")
    )
    return Amount(cpu, memory)


def _amount_from_alias(value: Any, *, field_name: str) -> Amount:
    if isinstance(value, Mapping):
        return extract_amount(value)
    if isinstance(value, (int, float, str)):
        return Amount(_scale_from_name("cpu", value, field_name), 0)
    raise InputError(f"{field_name!r} must be an amount object")


def _namespace_entries(value: Any) -> list[tuple[str, Mapping[str, Any]]]:
    if isinstance(value, Mapping):
        entries: list[tuple[str, Mapping[str, Any]]] = []
        for name, item in value.items():
            item_map = _as_mapping(item, f"namespace {name!r}")
            entries.append((str(name), item_map))
        return entries
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        entries = []
        for index, item in enumerate(value):
            item_map = _as_mapping(item, f"namespace record {index}")
            name = _pick(
                item_map,
                "name",
                "namespace",
                "namespace_id",
                "id",
                default=None,
            )
            if name in (None, ""):
                raise InputError(f"namespace record {index} has no name")
            entries.append((str(name), item_map))
        return entries
    raise InputError("namespaces must be an object or a list")


def load_namespace_config(
    source: str | Path | Mapping[str, Any] | PlatformSpec,
) -> PlatformSpec:
    """Load and validate a namespace declaration YAML file or mapping."""

    if isinstance(source, PlatformSpec):
        return source
    if isinstance(source, Mapping):
        raw: Mapping[str, Any] = source
    else:
        path = Path(source)
        if not path.exists():
            raise InputError(f"namespace declaration does not exist: {path}")
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise InputError(f"cannot read namespace YAML {path}: {exc}") from exc
        if isinstance(loaded, Sequence) and not isinstance(loaded, (str, bytes)):
            raw = {"namespaces": loaded}
        else:
            raw = _as_mapping(loaded or {}, "namespace declaration")

    ns_raw = _pick(
        raw,
        "namespaces",
        "projects",
        "surveys",
        "namespace_specs",
        "namespace",
        default=None,
    )
    if ns_raw is None:
        raise InputError("namespace declaration has no namespaces key")
    entries = _namespace_entries(ns_raw)
    if not entries:
        raise InputError("namespace declaration contains no namespaces")

    names = sorted({name for name, _ in entries})
    if len(names) != len(entries):
        raise InputError("duplicate namespace name in declaration")

    specs: dict[str, NamespaceSpec] = {}
    for name, item in entries:
        base_raw = _pick(
            item,
            "base",
            "base_quota",
            "guaranteed",
            "guarantee",
            "reserved",
            "base_resources",
            "base_quota_resources",
            "guaranteed_resources",
            default=None,
        )
        limit_raw = _pick(
            item,
            "limit",
            "hard_limit",
            "max",
            "hard_cap",
            "ceiling",
            "max_quota",
            "limit_resources",
            "cap",
            "cap_resources",
            default=None,
        )
        if base_raw is None and any(
            key in item
            for key in (
                "base_cpu",
                "base_memory",
                "base_mem",
                "guaranteed_cpu",
                "guaranteed_memory",
                "quota_cpu",
                "quota_memory",
            )
        ):
            base_raw = {
                "cpu": _pick(
                    item,
                    "base_cpu",
                    "guaranteed_cpu",
                    "quota_cpu",
                    default=0,
                ),
                "memory": _pick(
                    item,
                    "base_memory",
                    "base_mem",
                    "guaranteed_memory",
                    "quota_memory",
                    default=0,
                ),
            }
        if limit_raw is None and any(
            key in item
            for key in (
                "max_cpu",
                "max_memory",
                "max_mem",
                "hard_cpu",
                "hard_memory",
                "limit_cpu",
                "limit_memory",
                "cap_cpu",
                "cap_memory",
            )
        ):
            limit_raw = {
                "cpu": _pick(
                    item,
                    "max_cpu",
                    "hard_cpu",
                    "limit_cpu",
                    "cap_cpu",
                    default=0,
                ),
                "memory": _pick(
                    item,
                    "max_memory",
                    "max_mem",
                    "hard_memory",
                    "limit_memory",
                    "cap_memory",
                    default=0,
                ),
            }
        if base_raw is None and limit_raw is None:
            base_raw = _pick(
                item,
                "cpu",
                "memory",
                "cpu_quota",
                "memory_quota",
                default=None,
            )
            if base_raw is None:
                raise InputError(f"namespace {name!r} has neither base nor limit")
            base_raw = item
        if base_raw is None:
            base_raw = limit_raw
        if limit_raw is None:
            limit_raw = base_raw
        base = (
            extract_amount(base_raw)
            if isinstance(base_raw, Mapping)
            else _amount_from_alias(base_raw, field_name="base")
        )
        limit = (
            extract_amount(limit_raw)
            if isinstance(limit_raw, Mapping)
            else _amount_from_alias(limit_raw, field_name="limit")
        )
        if base.cpu < 0 or base.memory < 0:
            raise InputError(f"namespace {name!r} has a negative base quota")
        if limit.cpu < 0 or limit.memory < 0:
            raise InputError(f"namespace {name!r} has a negative hard limit")
        if not base.fits(limit):
            raise InputError(
                f"namespace {name!r} base quota {base.as_dict()} exceeds "
                f"hard limit {limit.as_dict()}"
            )
        priority = parse_int(
            _pick(
                item,
                "reclaim_priority",
                "preempt_priority",
                "priority",
                default=0,
            ),
            "reclaim_priority",
        )
        specs[name] = NamespaceSpec(name=name, base=base, limit=limit, reclaim_priority=priority)

    platform_raw = _pick(
        raw,
        "platform",
        "cluster",
        "capacity",
        "total_capacity",
        "platform_capacity",
        "allocatable",
        default=None,
    )
    capacity: Amount | None = None
    if isinstance(platform_raw, Mapping):
        capacity = extract_amount(platform_raw)
        if capacity == ZERO:
            nested_capacity = _pick(
                platform_raw,
                "capacity",
                "total",
                "allocatable",
                default=None,
            )
            if isinstance(nested_capacity, Mapping):
                capacity = extract_amount(nested_capacity)
    elif platform_raw is not None:
        capacity = _amount_from_alias(platform_raw, field_name="platform capacity")

    if capacity is None:
        cpu_capacity = _pick(
            raw,
            "platform_cpu",
            "total_cpu",
            "cpu_capacity",
            "allocatable_cpu",
            default=None,
        )
        mem_capacity = _pick(
            raw,
            "platform_memory",
            "total_memory",
            "memory_capacity",
            "allocatable_memory",
            default=None,
        )
        if cpu_capacity is not None or mem_capacity is not None:
            capacity = Amount(
                parse_int(cpu_capacity, "platform_cpu", 0),
                parse_int(mem_capacity, "platform_memory", 0),
            )
    if capacity is None:
        # A declaration without an explicit pool still has a well-defined
        # no-overcommit pool: the sum of hard limits.
        capacity = Amount(
            sum(spec.limit.cpu for spec in specs.values()),
            sum(spec.limit.memory for spec in specs.values()),
        )
    if capacity.cpu < 0 or capacity.memory < 0:
        raise InputError("platform capacity must be non-negative")
    sum_base = Amount(
        sum(spec.base.cpu for spec in specs.values()),
        sum(spec.base.memory for spec in specs.values()),
    )
    if sum_base.cpu > capacity.cpu or sum_base.memory > capacity.memory:
        raise InputError(
            "sum of namespace base quotas exceeds platform capacity: "
            f"{sum_base.as_dict()} > {capacity.as_dict()}"
        )

    platform_options = platform_raw if isinstance(platform_raw, Mapping) else {}
    units_raw = _pick(
        raw,
        "units",
        "unit",
        "quantum",
        "quantization",
        default=_pick(
            platform_options,
            "units",
            "unit",
            "quantum",
            "quantization",
            default=None,
        ),
    )
    units = {"cpu": "cpu", "memory": "memory"}
    if isinstance(units_raw, Mapping):
        for dim in ("cpu", "memory"):
            if dim in units_raw and units_raw[dim] is not None:
                units[dim] = str(units_raw[dim])
    elif isinstance(units_raw, str):
        units["cpu"] = units_raw
        units["memory"] = units_raw

    day_length = parse_int(
        _pick(
            raw,
            "day_length",
            "day_ticks",
            "period_length",
            default=_pick(
                platform_options,
                "day_length",
                "day_ticks",
                "period_length",
                default=24,
            ),
        ),
        "day_length",
    )
    if day_length <= 0:
        raise InputError("day_length must be positive")
    max_wait = parse_int(
        _pick(
            raw,
            "max_wait",
            "max_queue_wait",
            "queue_timeout",
            default=_pick(
                platform_options,
                "max_wait",
                "max_queue_wait",
                "queue_timeout",
                default=30,
            ),
        ),
        "max_wait",
    )
    if max_wait < 0:
        raise InputError("max_wait must be non-negative")
    allow_pool = _parse_bool(
        _pick(
            raw,
            "allow_pool_borrowing",
            "auto_borrow",
            "work_conserving",
            default=_pick(
                platform_options,
                "allow_pool_borrowing",
                "auto_borrow",
                "work_conserving",
                default=False,
            ),
        ),
        "allow_pool_borrowing",
    )

    return PlatformSpec(
        capacity=capacity,
        namespace_order=tuple(names),
        units=units,
        day_length=day_length,
        max_wait=max_wait,
        allow_pool_borrowing=allow_pool,
        namespaces=specs,
    )


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def load_records(source: str | Path | Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Load JSONL/JSON/YAML records, accepting a single object or arrays."""

    if isinstance(source, Sequence) and not isinstance(source, (str, bytes, bytearray)):
        records: list[dict[str, Any]] = []
        for index, item in enumerate(source):
            if not isinstance(item, Mapping):
                raise InputError(f"record {index} is not an object")
            records.append(dict(item))
        return records

    path = Path(source)
    if not path.exists():
        raise InputError(f"input file does not exist: {path}")
    text = path.read_text(encoding="utf-8")
    stripped = text.lstrip()
    if not stripped:
        return []

    suffix = path.suffix.lower()
    try:
        if suffix in {".yaml", ".yml"}:
            loaded = yaml.safe_load(text)
        elif stripped.startswith("["):
            loaded = json.loads(text)
        elif suffix == ".json":
            loaded = json.loads(text)
        else:
            loaded = [json.loads(line) for line in text.splitlines() if line.strip()]
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise InputError(f"cannot parse {path}: {exc}") from exc

    if isinstance(loaded, Mapping):
        # A JSONL file may also be a single object.  A bundle object with
        # named collections is flattened while preserving its group.
        collection_keys = {
            "requests",
            "request_events",
            "events",
            "borrows",
            "loans",
            "borrow_events",
            "returns",
            "repayments",
            "return_events",
            "workloads",
            "running_workloads",
            "active_workloads",
        }
        matching = [key for key in collection_keys if key in loaded]
        if matching:
            records = []
            for key in matching:
                group = loaded[key]
                if not isinstance(group, Sequence) or isinstance(group, (str, bytes)):
                    raise InputError(f"bundle key {key!r} must contain a list")
                group_kind = None
                if "request" in key:
                    group_kind = "request"
                elif "borrow" in key or key == "loans":
                    group_kind = "borrow"
                elif "return" in key or "repay" in key:
                    group_kind = "return"
                elif "workload" in key:
                    group_kind = "workload"
                for item in group:
                    if not isinstance(item, Mapping):
                        raise InputError(f"bundle key {key!r} contains a non-object")
                    record = dict(item)
                    if group_kind and not any(
                        name in record for name in ("type", "kind", "event", "event_type")
                    ):
                        record["_group"] = group_kind
                    records.append(record)
            return records
        return [dict(loaded)]
    if not isinstance(loaded, list):
        raise InputError(f"{path} does not contain records")
    result = []
    for index, item in enumerate(loaded):
        if not isinstance(item, Mapping):
            raise InputError(f"record {index} in {path} is not an object")
        result.append(dict(item))
    return result


def load_jsonl(source: str | Path | Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Backward-compatible name for the generic record loader."""

    return load_records(source)


_KIND_ALIASES = {
    "request": {
        "request",
        "request_arrival",
        "arrival",
        "admission_request",
        "submit",
        "job_request",
        "workload_request",
        "reserve",
    },
    "borrow": {
        "borrow",
        "loan",
        "lend",
        "borrow_event",
        "loan_create",
        "loan_created",
        "allocate_loan",
    },
    "return": {
        "return",
        "repay",
        "repayment",
        "release",
        "loan_return",
        "return_event",
        "loan_returned",
    },
    "workload": {
        "workload",
        "active_workload",
        "running_workload",
        "in_use",
        "job",
        "workload_declaration",
    },
    "workload_end": {
        "workload_end",
        "workload_finish",
        "workload_finished",
        "job_end",
        "job_finish",
        "finish",
        "completion",
        "complete",
    },
}


def _normalise_kind(record: Mapping[str, Any]) -> str:
    group = record.get("_group")
    if group in {"request", "borrow", "return", "workload"}:
        return str(group)
    raw = _pick(record, "type", "kind", "event", "event_type", default=None)
    if raw is not None:
        text = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
        for kind, aliases in _KIND_ALIASES.items():
            if text in aliases:
                return kind
    # Infer only from strongly indicative fields.  This keeps a request with a
    # borrower-like "source" field from being mistaken for a loan.
    if any(key in record for key in ("return_id", "repayment_id", "loan_returned")):
        return "return"
    if "loan_id" in record and any(
        key in record
        for key in (
            "lender",
            "borrower",
            "from",
            "to",
            "donor",
            "lender_ns",
            "borrower_ns",
            "to_ns",
            "from_ns",
        )
    ):
        return "borrow"
    if "workload_id" in record and any(
        key in record
        for key in (
            "remaining_runtime",
            "remaining_time",
            "remaining_duration",
            "remaining",
            "remaining_ticks",
            "runtime",
            "duration",
        )
    ):
        return "workload"
    if any(key in record for key in ("request_id", "req_id")):
        return "request"
    raise InputError(f"cannot determine record type: {_canonical(record)}")


def _time_of(record: Mapping[str, Any], default: int = 0) -> int:
    value = _pick(
        record,
        "time",
        "at",
        "t",
        "timestamp",
        "logical_time",
        "logical_tick",
        "tick",
        "submit_time",
        "submit_at",
        "arrival_time",
        "start_time",
        default=default,
    )
    return parse_int(value, "time", default)


def _namespace_of(record: Mapping[str, Any], *, field: str = "namespace") -> str:
    value = _pick(
        record,
        field,
        "namespace",
        "ns",
        "project",
        "survey",
        "tenant",
        default=None,
    )
    if value is None or str(value).strip() == "":
        raise InputError(f"record has no {field}")
    return str(value)


def _string_tuple(record: Mapping[str, Any], *names: str) -> tuple[str, ...]:
    value = _pick(record, *names, default=())
    if value is None:
        return ()
    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip())
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return tuple(str(item) for item in value if str(item) != "")
    return (str(value),)


def parse_request(
    record: Mapping[str, Any],
    index: int,
    *,
    default_wait: int = 30,
    default_time: int = 0,
) -> Request:
    request_id_raw = _pick(record, "request_id", "req_id", "id", default=None)
    request_id = (
        f"request-{index:08d}"
        if request_id_raw is None or str(request_id_raw) == ""
        else str(request_id_raw)
    )
    peak_raw = _pick(record, "peak", "is_peak", "peak_hour", default=None)
    peak = None if peak_raw is None else _parse_bool(peak_raw, "peak")
    max_wait = parse_int(
        _pick(record, "max_wait", "max_queue_wait", "queue_timeout", default=default_wait),
        "max_wait",
    )
    return Request(
        request_id=request_id,
        namespace=_namespace_of(record),
        amount=extract_amount(record),
        submit_time=_time_of(record, default_time),
        duration=parse_int(
            _pick(
                record,
                "duration",
                "runtime",
                "run_time",
                "remaining_runtime",
                "ticks",
                default=1,
            ),
            "duration",
            1,
        ),
        priority=parse_int(
            _pick(record, "queue_priority", "priority", "weight", default=0),
            "queue_priority",
            0,
        ),
        max_wait=max_wait,
        peak=peak,
        source_index=index,
        canonical=_canonical(record),
    )


def parse_loan(record: Mapping[str, Any], index: int, *, default_time: int = 0) -> Loan:
    loan_id_raw = _pick(record, "loan_id", "borrow_id", "id", default=None)
    loan_id = (
        f"loan-{index:08d}"
        if loan_id_raw is None or str(loan_id_raw) == ""
        else str(loan_id_raw)
    )
    lender_raw = _pick(
        record,
        "lender",
        "from",
        "source",
        "donor",
        "lender_namespace",
        "from_namespace",
        "lender_ns",
        "from_ns",
        default=None,
    )
    borrower_raw = _pick(
        record,
        "borrower",
        "to",
        "target",
        "recipient",
        "borrower_namespace",
        "to_namespace",
        "borrower_ns",
        "to_ns",
        default=None,
    )
    start_time = _time_of(record, default_time)
    expiry_raw = _pick(
        record,
        "expiry",
        "expires_at",
        "expire_at",
        "expire_time",
        "expiry_time",
        "deadline",
        "due_time",
        default=None,
    )
    if expiry_raw is None:
        ttl = _pick(record, "ttl", "lease", "lease_ticks", default=None)
        expiry = None if ttl is None else start_time + parse_int(ttl, "ttl")
    else:
        expiry = parse_int(expiry_raw, "expiry")
    return Loan(
        loan_id=loan_id,
        lender=None if lender_raw is None or str(lender_raw) == "" else str(lender_raw),
        borrower=(
            None if borrower_raw is None or str(borrower_raw) == "" else str(borrower_raw)
        ),
        amount=extract_amount(record),
        start_time=start_time,
        expiry=expiry,
        reclaim_priority=parse_int(
            _pick(
                record,
                "reclaim_priority",
                "preempt_priority",
                "priority",
                default=0,
            ),
            "reclaim_priority",
            0,
        ),
        workload_ids=_string_tuple(
            record, "workload_ids", "workload_id", "workload", "used_by"
        ),
        source_index=index,
        canonical=_canonical(record),
        original_expiry=expiry,
    )


def parse_workload(
    record: Mapping[str, Any],
    index: int,
    *,
    default_time: int = 0,
) -> Workload:
    workload_id_raw = _pick(record, "workload_id", "job_id", "id", default=None)
    workload_id = (
        f"workload-{index:08d}"
        if workload_id_raw is None or str(workload_id_raw) == ""
        else str(workload_id_raw)
    )
    start = parse_int(
        _pick(
            record,
            "start_time",
            "started_at",
            "activated_at",
            "time",
            "at",
            default=default_time,
        ),
        "start_time",
        default_time,
    )
    end_raw = _pick(record, "end_time", "ends_at", "finish_time", default=None)
    remaining_raw = _pick(
        record,
        "remaining_runtime",
        "remaining_time",
        "remaining_duration",
        "remaining",
        "remaining_ticks",
        "runtime",
        "duration",
        "run_time",
        default=None,
    )
    if remaining_raw is None and end_raw is not None:
        remaining = parse_int(end_raw, "end_time") - start
    else:
        remaining = parse_int(remaining_raw, "remaining_runtime", 1)
    return Workload(
        workload_id=workload_id,
        namespace=_namespace_of(record),
        amount=extract_amount(record),
        start_time=start,
        remaining_runtime=remaining,
        loan_ids=_string_tuple(record, "loan_ids", "loan_id", "borrow_id", "uses_loan"),
        source_index=index,
        canonical=_canonical(record),
    )


def parse_event(record: Mapping[str, Any], index: int, *, default_time: int = 0) -> RecordEvent:
    kind = _normalise_kind(record)
    if kind not in {"return", "workload_end"}:
        raise InputError(f"record {index} is not a lifecycle event")
    event_id_raw = _pick(
        record,
        "event_id",
        "return_id",
        "repayment_id",
        "id",
        default=None,
    )
    event_id = (
        f"{kind}-{index:08d}"
        if event_id_raw is None or str(event_id_raw) == ""
        else str(event_id_raw)
    )
    payload = dict(record)
    payload["_kind"] = kind
    return RecordEvent(
        kind=kind,
        time=_time_of(record, default_time),
        event_id=event_id,
        payload=payload,
        source_index=index,
        canonical=_canonical(record),
    )


@dataclass(slots=True)
class Bundle:
    platform: PlatformSpec
    requests: list[Request] = field(default_factory=list)
    loans: list[Loan] = field(default_factory=list)
    events: list[RecordEvent] = field(default_factory=list)
    workloads: list[Workload] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _records_from(source: Any, *, group: str | None = None) -> list[dict[str, Any]]:
    if source is None:
        return []
    records = load_records(source)
    if group:
        for record in records:
            record.setdefault("_group", group)
    return records


def load_bundle(
    namespaces: str | Path | Mapping[str, Any] | PlatformSpec,
    requests: str | Path | Sequence[Mapping[str, Any]] | None = None,
    events: str | Path | Sequence[Mapping[str, Any]] | None = None,
    workloads: str | Path | Sequence[Mapping[str, Any]] | None = None,
) -> Bundle:
    """Load a complete arbitration batch from local files.

    Events may be supplied in one mixed stream, or separated by file.  Records
    from all streams are classified by their declared type and then merged.
    """

    platform = load_namespace_config(namespaces)
    bundle = Bundle(platform=platform)

    request_records = _records_from(requests, group="request")
    event_records = _records_from(events)
    workload_records = _records_from(workloads, group="workload")

    all_records: list[tuple[str, dict[str, Any]]] = []
    for origin, records in (
        ("requests", request_records),
        ("events", event_records),
        ("workloads", workload_records),
    ):
        for record in records:
            all_records.append((origin, record))

    # Keep a source index based on canonical content, not input order.  The
    # arbiter sorts again, but this makes generated identifiers reproducible.
    all_records.sort(key=lambda pair: (_canonical(pair[1]), pair[0]))
    for index, (origin, record) in enumerate(all_records):
        try:
            kind = _normalise_kind(record)
        except InputError as exc:
            bundle.warnings.append(f"ignored record from {origin}: {exc}")
            continue
        if kind == "request":
            bundle.requests.append(parse_request(record, index, default_wait=platform.max_wait))
        elif kind == "borrow":
            bundle.loans.append(parse_loan(record, index))
        elif kind == "workload":
            bundle.workloads.append(parse_workload(record, index))
        elif kind in {"return", "workload_end"}:
            bundle.events.append(parse_event(record, index))
        else:  # pragma: no cover - guarded by _normalise_kind
            bundle.warnings.append(f"ignored record from {origin} with kind {kind}")
    return bundle


def load_events(
    source: str | Path | Sequence[Mapping[str, Any]],
    *,
    namespaces: str | Path | Mapping[str, Any] | None = None,
) -> list[RecordEvent]:
    """Convenience API for loading only lifecycle events."""

    default_wait = 30
    if namespaces is not None:
        default_wait = load_namespace_config(namespaces).max_wait
    result = []
    for index, record in enumerate(load_records(source)):
        try:
            kind = _normalise_kind(record)
        except InputError:
            continue
        if kind in {"return", "workload_end"}:
            result.append(parse_event(record, index, default_time=0))
    return result


def load_workloads(source: str | Path | Sequence[Mapping[str, Any]]) -> list[Workload]:
    result = []
    for index, record in enumerate(load_records(source)):
        kind = _normalise_kind(record)
        if kind == "workload":
            result.append(parse_workload(record, index))
    return result


def iter_bundle_records(bundle: Bundle) -> Iterable[Any]:
    yield from bundle.requests
    yield from bundle.loans
    yield from bundle.events
    yield from bundle.workloads
