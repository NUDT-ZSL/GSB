#!/usr/bin/env python3
"""Deterministic resource-quota admission with a transactional SQLite ledger.

Only the Python standard library is used.  The public command-line interface is
documented in README.md; the module is also importable for small integrations.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
import re
import signal
import sqlite3
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence


LEDGER_VERSION = 1
RESOURCE_ORDER = ("cpu_millicores", "memory_mib", "ephemeral_storage_mib")
RESOURCE_LABELS = {
    "cpu_millicores": "cpu",
    "memory_mib": "memory",
    "ephemeral_storage_mib": "ephemeral_storage",
}

E_INPUT = "E_INPUT"
E_SCHEMA = "E_SCHEMA"
E_DUP_QUOTA = "E_DUP_QUOTA"
E_DUP_REQUEST = "E_DUP_REQUEST"
E_DUP_CAPACITY = "E_DUP_CAPACITY"
E_BATCH_EXISTS = "E_BATCH_EXISTS"
E_LEDGER_VERSION = "E_LEDGER_VERSION"
E_LEDGER = "E_LEDGER"
E_RELEASE_NOT_FOUND = "E_RELEASE_NOT_FOUND"
E_RELEASE_ALREADY_RELEASED = "E_RELEASE_ALREADY_RELEASED"
E_BATCH_UNKNOWN = "E_BATCH_UNKNOWN"
E_INTERRUPTED = "E_INTERRUPTED"
E_INTERNAL = "E_INTERNAL"

EXIT_OK = 0
EXIT_BUSINESS = 2
EXIT_LEDGER_VERSION = 3
EXIT_LEDGER = 4
EXIT_INTERRUPTED = 130


class BusinessError(Exception):
    """A deliberately reported business failure."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: Any = None,
        exit_code: int = EXIT_BUSINESS,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.exit_code = exit_code

    def as_report(self) -> dict[str, Any]:
        report: dict[str, Any] = {
            "ok": False,
            "code": self.code,
            "message": self.message,
        }
        if self.details is not None:
            report["details"] = self.details
        if self.code == E_DUP_QUOTA and isinstance(self.details, dict):
            report["conflicts"] = self.details.get("conflicts", [])
        if self.code == E_LEDGER and isinstance(self.details, dict):
            report["first_mismatch"] = self.details.get("first_mismatch")
        return report


class InterruptedRun(Exception):
    def __init__(self, signum: int) -> None:
        super().__init__(f"interrupted by signal {signum}")
        self.signum = signum


@dataclass(frozen=True)
class ResourceRequest:
    request_id: str
    namespace: str
    priority: int
    submit_time_us: int
    submit_time_raw: Any
    resources: dict[str, int]
    expires_at_us: int | None
    source: str


@dataclass(frozen=True)
class ReleaseEvent:
    request_id: str
    at_us: int
    at_raw: Any
    source: str

    @property
    def ordering_key(self) -> tuple[int, str, str]:
        return (self.at_us, self.request_id, self.source)


@dataclass
class InputBundle:
    quotas: dict[str, dict[str, int]]
    requests: list[ResourceRequest]
    releases: list[ReleaseEvent]
    cluster_capacity: dict[str, int] | None
    logical_time_us: int | None
    quota_sources: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    duplicate_quotas: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    input_dir: str = ""


def _norm_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _find_alias(mapping: Mapping[str, Any], aliases: Sequence[str]) -> tuple[str, Any] | None:
    lookup = {_norm_key(key): key for key in mapping}
    for alias in aliases:
        real_key = lookup.get(_norm_key(alias))
        if real_key is not None:
            return real_key, mapping[real_key]
    return None


def _first_alias(mapping: Mapping[str, Any], aliases: Sequence[str], default: Any = None) -> Any:
    found = _find_alias(mapping, aliases)
    return default if found is None else found[1]


def _nested(mapping: Mapping[str, Any], *path: str) -> Any:
    current: Any = mapping
    for part in path:
        if not isinstance(current, Mapping):
            return None
        found = _find_alias(current, (part,))
        current = None if found is None else found[1]
    return current


def _schema_kind(document: Mapping[str, Any]) -> str | None:
    value = _first_alias(
        document,
        ("schema_version", "schemaVersion", "schema", "quota_schema", "format_version"),
    )
    if value is None:
        api_version = _first_alias(document, ("apiVersion", "api_version"))
        kind = _first_alias(document, ("kind", "type"))
        if api_version is not None and _norm_key(kind) == "resourcequota":
            value = api_version
    if value is None:
        return None
    normalized = _norm_key(value)
    version_one_names = {
        "1",
        "10",
        "v1",
        "v10",
        "quota1",
        "quotav1",
        "resourcequota1",
        "resourcequotav1",
        "schema1",
        "schemav1",
        "load1",
        "loadv1",
        "request1",
        "requestv1",
        "task1",
        "taskv1",
    }
    version_two_names = {
        "2",
        "20",
        "v2",
        "v20",
        "quota2",
        "quotav2",
        "resourcequota2",
        "resourcequotav2",
        "schema2",
        "schemav2",
        "load2",
        "loadv2",
        "request2",
        "requestv2",
        "task2",
        "taskv2",
    }
    if normalized in version_one_names:
        return "v1"
    if normalized in version_two_names:
        return "v2"
    raise BusinessError(
        E_SCHEMA,
        f"unsupported schema version {value!r}; supported versions are v1 and v2",
        details={"schema_version": value},
    )


def _namespace_of(document: Mapping[str, Any], parent: Mapping[str, Any] | None = None) -> str | None:
    value = _first_alias(
        document,
        ("namespace", "namespace_name", "ns", "ns_name", "namespaceName", "tenant"),
    )
    if value is None:
        value = _nested(document, "metadata", "namespace")
    if value is None:
        value = _nested(document, "spec", "namespace")
    if value is None and parent:
        value = _namespace_of(parent)
    if value is None:
        return None
    namespace = str(value).strip()
    return namespace or None


def _source_id_of(document: Mapping[str, Any]) -> str | None:
    value = _first_alias(
        document,
        ("source_id", "sourceId", "declaration_id", "declarationId", "uid", "id"),
    )
    if value is None:
        value = _nested(document, "metadata", "uid")
    if value is None:
        value = _nested(document, "metadata", "name")
    return None if value is None else str(value)


def _resource_alias(key: str) -> tuple[str, str] | None:
    normalized = _norm_key(key)
    cpu_milli = {
        "cpumillicores",
        "cpumillicore",
        "millicores",
        "millicore",
        "millicpu",
        "cpumillis",
        "cpumilli",
        "mcpu",
        "cpum",
        "cpu_m",
    }
    if normalized in cpu_milli:
        return "cpu_millicores", "milli"
    cpu_core = {
        "cpu",
        "cores",
        "core",
        "vcpu",
        "vcpus",
        "cpucores",
        "cpucore",
        "cpucount",
        "cpulimit",
        "requestedcpu",
    }
    if normalized in cpu_core:
        return "cpu_millicores", "core"
    memory_gib = {
        "memorygib",
        "memorygibibytes",
        "memgib",
        "memorygb",
        "memgb",
        "memoryg",
        "memg",
    }
    if normalized in memory_gib:
        return "memory_mib", "gib"
    memory_mib = {
        "memory",
        "mem",
        "memorymib",
        "memorymebibytes",
        "memmib",
        "memorymb",
        "memmb",
        "memorym",
        "memm",
        "memorymi",
        "memmi",
    }
    if normalized in memory_mib:
        return "memory_mib", "mib"
    storage_gib = {
        "ephemeralstoragegib",
        "ephemeralstoragegibibytes",
        "ephemeralstoragegb",
        "storagegib",
        "storagegb",
        "scratchgib",
        "scratchgb",
        "tempstoragegib",
        "tempstoragegb",
        "localstoragegib",
        "localstoragegb",
        "temporarystoragegib",
        "temporarystoragegb",
        "tmpstoragegib",
        "tmpstoragegb",
        "scratchstoragegib",
        "scratchstoragegb",
    }
    if normalized in storage_gib:
        return "ephemeral_storage_mib", "gib"
    storage_mib = {
        "ephemeralstorage",
        "ephemeralstoragemib",
        "ephemeralstoragemb",
        "ephemeral",
        "storage",
        "storagemib",
        "storagemb",
        "scratch",
        "scratchmib",
        "scratchmb",
        "tempstorage",
        "tempstoragemib",
        "tempstoragemb",
        "localstorage",
        "localstoragemib",
        "localstoragemb",
        "temporarystorage",
        "temporarystoragemib",
        "temporarystoragemb",
        "tmpstoragemib",
        "tmpstoragemb",
        "scratchstoragemib",
        "scratchstoragemb",
        "tmpstorage",
        "scratchstorage",
    }
    if normalized in storage_mib:
        return "ephemeral_storage_mib", "mib"
    return None


_QUANTITY_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([A-Za-z%]*)\s*$"
)


def _unit_kind(value: Any, fallback: str) -> str:
    normalized = _norm_key(value)
    if normalized in {"", "auto", "default"}:
        return fallback
    if normalized in {"core", "cores", "vcpu", "vcpus"}:
        return "core"
    if normalized in {"millicore", "millicores", "millicpu", "mcpu", "m"}:
        return "milli"
    if normalized in {"gi", "gib", "gibibyte", "gibibytes", "gb", "gigabyte", "gigabytes"}:
        return "gib"
    if normalized in {"mi", "mib", "mebibyte", "mebibytes", "mb", "megabyte", "megabytes"}:
        return "mib"
    raise BusinessError(E_INPUT, f"unsupported quantity unit {value!r}")


def _ceil_decimal(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def parse_quantity(value: Any, fallback_unit: str, *, field_name: str = "quantity") -> int:
    """Convert a quantity to integer millicores or MiB.

    Bare values use ``fallback_unit``.  Strings may use Kubernetes-style
    suffixes (m, Mi, Gi, ...) or the explicit units accepted by aliases.
    """

    if isinstance(value, bool) or value is None:
        raise BusinessError(E_INPUT, f"{field_name} must be a number or quantity string")
    if isinstance(value, Mapping):
        raw_value = _first_alias(value, ("value", "amount", "quantity"))
        if raw_value is None:
            raise BusinessError(E_INPUT, f"{field_name} object is missing value/amount")
        raw_unit = _first_alias(value, ("unit", "units", "scale"), fallback_unit)
        return parse_quantity(raw_value, _unit_kind(raw_unit, fallback_unit), field_name=field_name)
    if isinstance(value, int):
        amount = Decimal(value)
        suffix = ""
    elif isinstance(value, (float, Decimal)):
        amount = Decimal(str(value))
        suffix = ""
    elif isinstance(value, str):
        match = _QUANTITY_RE.match(value)
        if not match:
            raise BusinessError(E_INPUT, f"invalid quantity {value!r} for {field_name}")
        try:
            amount = Decimal(match.group(1))
        except InvalidOperation as exc:
            raise BusinessError(E_INPUT, f"invalid quantity {value!r} for {field_name}") from exc
        suffix = match.group(2)
    else:
        raise BusinessError(E_INPUT, f"invalid quantity type for {field_name}: {type(value).__name__}")

    if amount < 0:
        raise BusinessError(E_INPUT, f"{field_name} must not be negative")

    unit = fallback_unit
    normalized_suffix = _norm_key(suffix)
    if normalized_suffix:
        if fallback_unit in {"core", "milli"}:
            if normalized_suffix in {"m", "mcpu", "millicore", "millicores", "millicpu"}:
                unit = "milli"
            elif normalized_suffix in {"core", "cores", "vcpu", "vcpus"}:
                unit = "core"
            else:
                raise BusinessError(
                    E_INPUT,
                    f"CPU quantity {value!r} has unsupported unit suffix",
                )
        else:
            memory_units = {
                "b": Decimal(1) / Decimal(1024 * 1024),
                "byte": Decimal(1) / Decimal(1024 * 1024),
                "bytes": Decimal(1) / Decimal(1024 * 1024),
                "k": Decimal(1000) / Decimal(1024 * 1024),
                "kb": Decimal(1000) / Decimal(1024 * 1024),
                "m": Decimal(1000 * 1000) / Decimal(1024 * 1024),
                "mb": Decimal(1000 * 1000) / Decimal(1024 * 1024),
                "g": Decimal(1000**3) / Decimal(1024 * 1024),
                "gb": Decimal(1000**3) / Decimal(1024 * 1024),
                "t": Decimal(1000**4) / Decimal(1024 * 1024),
                "tb": Decimal(1000**4) / Decimal(1024 * 1024),
                "ki": Decimal(1) / Decimal(1024),
                "kib": Decimal(1) / Decimal(1024),
                "mib": Decimal(1),
                "mi": Decimal(1),
                "mebibyte": Decimal(1),
                "mebibytes": Decimal(1),
                "gi": Decimal(1024),
                "gib": Decimal(1024),
                "gibibyte": Decimal(1024),
                "gibibytes": Decimal(1024),
                "ti": Decimal(1024 * 1024),
                "tib": Decimal(1024 * 1024),
            }
            if normalized_suffix not in memory_units:
                raise BusinessError(
                    E_INPUT,
                    f"memory/storage quantity {value!r} has unsupported unit suffix",
                )
            return _ceil_decimal(amount * memory_units[normalized_suffix])

    if unit == "milli":
        return _ceil_decimal(amount)
    if unit == "core":
        return _ceil_decimal(amount * Decimal(1000))
    if unit == "gib":
        return _ceil_decimal(amount * Decimal(1024))
    if unit == "mib":
        return _ceil_decimal(amount)
    raise BusinessError(E_INPUT, f"internal unsupported fallback unit {unit!r}")


def _parse_resource_mapping(
    mapping: Mapping[str, Any],
    *,
    context: str,
    duplicate_code: str = E_INPUT,
    namespace: str | None = None,
) -> dict[str, int]:
    resources: dict[str, int] = {}
    sources: dict[str, tuple[str, int]] = {}
    for key, value in mapping.items():
        alias = _resource_alias(str(key))
        if alias is None:
            continue
        canonical, fallback = alias
        amount = parse_quantity(
            value,
            fallback,
            field_name=f"{context}.{key}",
        )
        if canonical in resources:
            previous_key, previous_amount = sources[canonical]
            if previous_amount != amount:
                first_source = f"{context}.{previous_key}"
                second_source = f"{context}.{key}"
                raise BusinessError(
                    duplicate_code,
                    f"{context} declares conflicting values for resource {canonical}",
                    details={
                        "conflicts": [
                            {
                                "namespace": namespace or context,
                                "resource": canonical,
                                "values": [
                                    {"amount": previous_amount, "source": first_source},
                                    {"amount": amount, "source": second_source},
                                ],
                                "sources": [first_source, second_source],
                            }
                        ]
                    },
                )
            continue
        resources[canonical] = amount
        sources[canonical] = (str(key), amount)
    return resources


def _locate_resource_mapping(document: Mapping[str, Any]) -> Mapping[str, Any] | None:
    candidates = [
        _nested(document, "spec", "hard"),
        _nested(document, "spec", "resources", "requests"),
        _nested(document, "spec", "resources", "limits"),
        _nested(document, "spec", "resources"),
        _first_alias(document, ("capacity",)),
        _first_alias(document, ("quota", "resource_quota", "resourceQuota")),
        _first_alias(document, ("quotas", "resource_quotas", "resourceQuotas")),
        _first_alias(document, ("hard",)),
        _first_alias(document, ("limits", "resource_limits", "resourceLimits")),
        _first_alias(document, ("resources",)),
        _first_alias(
            document,
            (
                "requests",
                "resource_requests",
                "resourceRequests",
                "resource_request",
            ),
        ),
        _first_alias(document, ("demand", "requirements", "usage")),
    ]
    for candidate in candidates:
        if isinstance(candidate, Mapping) and any(
            _resource_alias(str(key)) is not None for key in candidate
        ):
            return candidate
    if any(_resource_alias(str(key)) is not None for key in document):
        return document
    return None


def _parse_timestamp_us(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool) or value is None:
        raise BusinessError(E_INPUT, f"{field_name} is required")
    if isinstance(value, (int, float, Decimal)):
        try:
            number = Decimal(str(value))
        except InvalidOperation as exc:
            raise BusinessError(E_INPUT, f"invalid {field_name}: {value!r}") from exc
        magnitude = abs(number)
        if magnitude >= Decimal("1e14"):
            return _ceil_decimal(number)
        if magnitude >= Decimal("1e11"):
            return _ceil_decimal(number * Decimal(1_000))
        return _ceil_decimal(number * Decimal(1_000_000))
    if not isinstance(value, str):
        raise BusinessError(E_INPUT, f"invalid {field_name}: {value!r}")
    text = value.strip()
    try:
        return _ceil_decimal(Decimal(text) * Decimal(1_000_000))
    except InvalidOperation:
        pass
    iso = text
    if iso.endswith(("Z", "z")):
        iso = iso[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(iso)
    except ValueError as exc:
        raise BusinessError(E_INPUT, f"invalid {field_name}: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return int(parsed.timestamp() * 1_000_000)


def _format_timestamp_us(value: int | None) -> str | None:
    if value is None:
        return None
    seconds, micros = divmod(value, 1_000_000)
    stamp = dt.datetime.fromtimestamp(seconds, tz=dt.timezone.utc).replace(microsecond=micros)
    return stamp.isoformat().replace("+00:00", "Z")


def _priority(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool) or value is None:
        raise BusinessError(E_INPUT, f"{field_name} is required")
    if isinstance(value, int):
        return value
    if isinstance(value, (float, Decimal)):
        number = Decimal(str(value))
        if number != number.to_integral_value():
            raise BusinessError(E_INPUT, f"{field_name} must be an integer")
        return int(number)
    if isinstance(value, str):
        aliases = {"critical": 1000, "urgent": 900, "high": 500, "normal": 0, "low": -100}
        normalized = _norm_key(value)
        if normalized in aliases:
            return aliases[normalized]
        try:
            return int(value.strip())
        except ValueError as exc:
            raise BusinessError(E_INPUT, f"invalid {field_name}: {value!r}") from exc
    raise BusinessError(E_INPUT, f"invalid {field_name}: {value!r}")


def _json_documents(path: Path) -> Iterator[tuple[str, Any]]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise BusinessError(E_INPUT, f"cannot read JSON input {path}: {exc}") from exc
    if isinstance(document, list):
        for index, item in enumerate(document):
            yield f"{path}#{index}", item
    else:
        yield str(path), document


def _quota_nodes(document: Mapping[str, Any]) -> Iterator[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    kind = _norm_key(_first_alias(document, ("kind", "type"), ""))
    if kind in {"resourcequota", "quota"}:
        yield document, {}
        return
    for list_name in ("quotas", "namespaces", "resource_quotas", "resourceQuotas"):
        found = _find_alias(document, (list_name,))
        if found and isinstance(found[1], list):
            for item in found[1]:
                if isinstance(item, Mapping):
                    yield item, document
            return
    if _locate_resource_mapping(document) is not None and _namespace_of(document):
        yield document, {}


def _request_nodes(document: Mapping[str, Any]) -> Iterator[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    kind = _norm_key(_first_alias(document, ("kind", "type"), ""))
    if kind in {
        "release",
        "releaseevent",
        "event",
        "quota",
        "resourcequota",
        "cluster",
        "clustercapacity",
        "capacity",
        "clusterquota",
        "batch",
        "batchmetadata",
    }:
        return
    for list_name in ("requests", "loads", "templates", "load_templates", "loadTemplates", "jobs"):
        found = _find_alias(document, (list_name,))
        if found and isinstance(found[1], list):
            for item in found[1]:
                if isinstance(item, Mapping):
                    yield item, document
            return
    request_id = _first_alias(document, ("request_id", "requestId", "task_id", "job_id"))
    if request_id is None:
        request_id = _nested(document, "metadata", "name")
    if request_id is not None and _locate_resource_mapping(document) is not None:
        yield document, {}


def _release_nodes(document: Mapping[str, Any]) -> Iterator[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    kind = _norm_key(_first_alias(document, ("kind", "type"), ""))
    if kind in {"release", "releaseevent"}:
        yield document, {}
        return
    if kind == "event" and _norm_key(_first_alias(document, ("type",), "")) == "release":
        yield document, {}
        return
    for list_name in ("releases", "release_events", "releaseEvents", "events"):
        found = _find_alias(document, (list_name,))
        if found and isinstance(found[1], list):
            for item in found[1]:
                if isinstance(item, Mapping):
                    yield item, document
            return
    event_type = _norm_key(_first_alias(document, ("event_type", "eventType"), ""))
    if event_type in {"release", "released"} and _first_alias(
        document, ("request_id", "requestId", "id")
    ) is not None:
        yield document, {}


def _cluster_nodes(document: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    kind = _norm_key(_first_alias(document, ("kind", "type"), ""))
    if kind in {"cluster", "clustercapacity", "capacity", "clusterquota"}:
        yield document
        return
    for alias in ("cluster_capacity", "clusterCapacity", "cluster", "cluster_quota"):
        found = _find_alias(document, (alias,))
        if found and isinstance(found[1], Mapping):
            yield found[1]
            return


def _logical_time_from(document: Mapping[str, Any]) -> int | None:
    kind = _norm_key(_first_alias(document, ("kind", "type"), ""))
    value = _first_alias(document, ("logical_time", "logicalTime", "cutoff", "now", "at"))
    if value is None:
        return None
    if kind and kind not in {"batch", "batchmetadata", "run", "admissionbatch"}:
        return None
    if any(_resource_alias(str(key)) is not None for key in document):
        return None
    return _parse_timestamp_us(value, field_name="logical_time")


def _quota_wrapper(document: Mapping[str, Any]) -> Mapping[str, Any]:
    for alias in ("quota", "resource_quota", "resourceQuota", "hard", "limits"):
        found = _find_alias(document, (alias,))
        if found and isinstance(found[1], Mapping):
            nested = found[1]
            if any(_resource_alias(str(key)) is not None for key in nested):
                return nested
    return document


def load_input(input_dir: str | Path, *, logical_time_override: Any = None) -> InputBundle:
    root = Path(input_dir)
    if not root.exists() or not root.is_dir():
        raise BusinessError(E_INPUT, f"input directory does not exist: {root}")

    quota_declarations: list[dict[str, Any]] = []
    requests: list[ResourceRequest] = []
    releases: list[ReleaseEvent] = []
    cluster_declarations: list[tuple[str, dict[str, int]]] = []
    logical_times: list[tuple[str, int]] = []
    warnings: list[str] = []

    for path in sorted(root.rglob("*.json"), key=lambda item: str(item.relative_to(root))):
        for document_name, raw_document in _json_documents(path):
            if not isinstance(raw_document, Mapping):
                warnings.append(f"ignored non-object JSON document {document_name}")
                continue
            document = raw_document
            schema = _schema_kind(document)
            relative = str(path.relative_to(root))
            logical = _logical_time_from(document)
            if logical is not None:
                logical_times.append((document_name, logical))

            for node, parent in _quota_nodes(document):
                node_schema = _schema_kind(node) or schema
                namespace = _namespace_of(node, parent) or _namespace_of(document)
                if not namespace:
                    raise BusinessError(
                        E_INPUT,
                        f"quota declaration in {relative} has no namespace",
                        details={"source": relative},
                    )
                resource_mapping = _locate_resource_mapping(node)
                if resource_mapping is None:
                    resource_mapping = _quota_wrapper(node)
                parsed = _parse_resource_mapping(
                    resource_mapping,
                    context=f"{relative}:{namespace}",
                    duplicate_code=E_DUP_QUOTA,
                    namespace=namespace,
                )
                declared_source = _source_id_of(node) or _source_id_of(document)
                source = f"{relative}#{len(quota_declarations)}"
                if declared_source:
                    source += f"@{declared_source}"
                quota_declarations.append(
                    {
                        "namespace": namespace,
                        "resources": parsed,
                        "source": source,
                        "source_id": declared_source,
                        "schema": node_schema or "unspecified",
                    }
                )

            for node, parent in _request_nodes(document):
                node_schema = _schema_kind(node) or schema
                if node_schema is not None and node_schema not in {"v1", "v2"}:
                    raise BusinessError(E_SCHEMA, f"unsupported request schema {node_schema}")
                namespace = _namespace_of(node, parent) or _namespace_of(document)
                request_id_value = _first_alias(
                    node,
                    (
                        "request_id",
                        "requestId",
                        "task_id",
                        "job_id",
                        "template_id",
                        "id",
                        "uid",
                    ),
                )
                if request_id_value is None:
                    request_id_value = _nested(node, "metadata", "name")
                if request_id_value is None:
                    raise BusinessError(E_INPUT, f"request in {relative} has no request_id")
                if not namespace:
                    raise BusinessError(
                        E_INPUT,
                        f"request {request_id_value!r} in {relative} has no namespace",
                    )
                resource_mapping = _locate_resource_mapping(node)
                if resource_mapping is None:
                    raise BusinessError(
                        E_INPUT,
                        f"request {request_id_value!r} in {relative} has no resources",
                    )
                parsed = _parse_resource_mapping(
                    resource_mapping,
                    context=f"{relative}:{request_id_value}",
                )
                if not parsed:
                    raise BusinessError(
                        E_INPUT,
                        f"request {request_id_value!r} in {relative} has no supported "
                        "CPU, memory, or ephemeral-storage resources",
                    )
                for resource in RESOURCE_ORDER:
                    parsed.setdefault(resource, 0)

                priority_value = _first_alias(
                    node,
                    ("priority", "prio", "priority_class", "priorityClass", "urgency"),
                    0,
                )
                submit_value = _first_alias(
                    node,
                    (
                        "submit_time",
                        "submitTime",
                        "submitted_at",
                        "submittedAt",
                        "submitted",
                        "timestamp",
                        "at",
                    ),
                    0,
                )
                submit_us = _parse_timestamp_us(
                    submit_value,
                    field_name=f"request {request_id_value}.submit_time",
                )
                expires_value = _first_alias(
                    node,
                    (
                        "expires_at",
                        "expiresAt",
                        "expiry",
                        "deadline",
                        "timeout_at",
                        "timeoutAt",
                    ),
                )
                ttl_value = _first_alias(node, ("ttl_seconds", "ttlSeconds", "ttl"))
                if expires_value is not None and ttl_value is not None:
                    raise BusinessError(
                        E_INPUT,
                        f"request {request_id_value!r} declares both expiry and ttl",
                    )
                expires_us: int | None = None
                if expires_value is not None:
                    expires_us = _parse_timestamp_us(
                        expires_value,
                        field_name=f"request {request_id_value}.expires_at",
                    )
                elif ttl_value is not None:
                    ttl_seconds = Decimal(str(ttl_value))
                    if ttl_seconds < 0:
                        raise BusinessError(
                            E_INPUT,
                            f"request {request_id_value!r} has negative ttl",
                        )
                    expires_us = submit_us + _ceil_decimal(ttl_seconds * Decimal(1_000_000))
                if expires_us is not None and expires_us <= submit_us:
                    raise BusinessError(
                        E_INPUT,
                        f"request {request_id_value!r} expires at or before submission",
                    )
                requests.append(
                    ResourceRequest(
                        request_id=str(request_id_value),
                        namespace=namespace,
                        priority=_priority(
                            priority_value,
                            field_name=f"request {request_id_value}.priority",
                        ),
                        submit_time_us=submit_us,
                        submit_time_raw=submit_value,
                        resources=parsed,
                        expires_at_us=expires_us,
                        source=f"{relative}#{len(requests)}",
                    )
                )

            for node, _parent in _release_nodes(document):
                request_id_value = _first_alias(
                    node,
                    ("request_id", "requestId", "task_id", "job_id", "id", "uid"),
                )
                if request_id_value is None:
                    raise BusinessError(E_INPUT, f"release event in {relative} has no request_id")
                at_value = _first_alias(
                    node,
                    (
                        "at",
                        "release_time",
                        "releaseTime",
                        "released_at",
                        "releasedAt",
                        "timestamp",
                        "logical_time",
                        "time",
                    ),
                    0,
                )
                releases.append(
                    ReleaseEvent(
                        request_id=str(request_id_value),
                        at_us=_parse_timestamp_us(
                            at_value,
                            field_name=f"release {request_id_value}.at",
                        ),
                        at_raw=at_value,
                        source=f"{relative}#rel{len(releases)}",
                    )
                )

            for node in _cluster_nodes(document):
                resource_mapping = _locate_resource_mapping(node)
                if resource_mapping is None:
                    resource_mapping = node
                parsed = _parse_resource_mapping(
                    resource_mapping,
                    context=f"{relative}:cluster_capacity",
                )
                cluster_declarations.append((relative, parsed))

    quotas: dict[str, dict[str, int]] = {}
    quota_sources: dict[str, dict[str, list[str]]] = {}
    duplicate_quotas: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []

    for declaration in quota_declarations:
        namespace = declaration["namespace"]
        namespace_quota = quotas.setdefault(namespace, {resource: 0 for resource in RESOURCE_ORDER})
        source_map = quota_sources.setdefault(
            namespace,
            {resource: [] for resource in RESOURCE_ORDER},
        )
        for resource, amount in declaration["resources"].items():
            previous_values = [
                item
                for item in duplicate_quotas
                if item["namespace"] == namespace and item["resource"] == resource
            ]
            source_map[resource].append(declaration["source"])
            if not previous_values:
                namespace_quota[resource] = amount
                duplicate_quotas.append(
                    {
                        "namespace": namespace,
                        "resource": resource,
                        "amount": amount,
                        "sources": [declaration["source"]],
                    }
                )
                continue
            first = previous_values[0]
            first["sources"].append(declaration["source"])
            if first["amount"] != amount:
                conflicts.append(
                    {
                        "namespace": namespace,
                        "resource": resource,
                        "values": [
                            {"amount": first["amount"], "source": first["sources"][0]},
                            {"amount": amount, "source": declaration["source"]},
                        ],
                        "sources": list(first["sources"]),
                    }
                )

    if conflicts:
        raise BusinessError(
            E_DUP_QUOTA,
            "conflicting duplicate quota declarations; no value was selected",
            details={"conflicts": conflicts},
        )

    duplicate_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for item in duplicate_quotas:
        if len(item["sources"]) > 1:
            duplicate_by_key[(item["namespace"], item["resource"])] = item

    request_ids: dict[str, str] = {}
    for request in requests:
        if request.request_id in request_ids:
            raise BusinessError(
                E_DUP_REQUEST,
                f"duplicate request_id {request.request_id!r}",
                details={
                    "request_id": request.request_id,
                    "sources": [request_ids[request.request_id], request.source],
                },
            )
        request_ids[request.request_id] = request.source

    cluster_capacity: dict[str, int] | None = None
    if cluster_declarations:
        first_source, first_capacity = cluster_declarations[0]
        for source, capacity in cluster_declarations[1:]:
            if capacity != first_capacity:
                raise BusinessError(
                    E_DUP_CAPACITY,
                    "conflicting cluster capacity declarations",
                    details={
                        "sources": [first_source, source],
                        "values": [first_capacity, capacity],
                    },
                )
        cluster_capacity = {resource: first_capacity.get(resource) for resource in RESOURCE_ORDER}

    logical_values = {value for _source, value in logical_times}
    if len(logical_values) > 1 and logical_time_override is None:
        raise BusinessError(
            E_INPUT,
            "multiple conflicting logical_time declarations in batch metadata",
            details={"logical_times": logical_times},
        )
    logical_time_us = next(iter(logical_values), None)
    if logical_time_override is not None:
        logical_time_us = _parse_timestamp_us(
            logical_time_override,
            field_name="--logical-time",
        )
    if logical_time_us is None:
        logical_time_us = max(
            [0]
            + [request.submit_time_us for request in requests]
            + [release.at_us for release in releases]
        )

    if requests:
        for request in requests:
            if request.namespace not in quotas:
                quotas[request.namespace] = {resource: 0 for resource in RESOURCE_ORDER}
                quota_sources[request.namespace] = {
                    resource: [] for resource in RESOURCE_ORDER
                }
                warnings.append(
                    f"namespace {request.namespace} has no quota; using zero quota"
                )

    return InputBundle(
        quotas=quotas,
        requests=requests,
        releases=releases,
        cluster_capacity=cluster_capacity,
        logical_time_us=logical_time_us,
        quota_sources=quota_sources,
        duplicate_quotas=list(duplicate_by_key.values()),
        warnings=warnings,
        input_dir=str(root.resolve()),
    )


def _utc_now_text() -> str:
    return dt.datetime.now(tz=dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _atomic_write_json(path: str | Path, value: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
        text=True,
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, destination)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary_name)
        raise


class FileLock:
    """An advisory process lock covering the whole ledger operation."""

    def __init__(self, ledger_path: str | Path) -> None:
        self.ledger_path = str(ledger_path)
        self.handle: Any = None

    def __enter__(self) -> "FileLock":
        if self.ledger_path == ":memory:":
            return self
        path = Path(self.ledger_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = (path.parent / f".{path.name}.lock").open("a+", encoding="utf-8")
        fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        if self.handle is not None:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ledger_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    commit_seq INTEGER UNIQUE,
    logical_time_us INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    signal TEXT,
    input_dir TEXT,
    error_code TEXT,
    report_json TEXT
);

CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    namespace TEXT NOT NULL,
    priority INTEGER NOT NULL,
    submit_time_us INTEGER NOT NULL,
    sequence_no INTEGER NOT NULL,
    decision TEXT NOT NULL,
    cause TEXT,
    reasons_json TEXT,
    expires_at_us INTEGER,
    source TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS occupancies (
    request_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    namespace TEXT NOT NULL,
    cpu_millicores INTEGER NOT NULL,
    memory_mib INTEGER NOT NULL,
    ephemeral_storage_mib INTEGER NOT NULL,
    status TEXT NOT NULL,
    admitted_order INTEGER NOT NULL,
    expires_at_us INTEGER,
    released_at_us INTEGER,
    release_reason TEXT,
    release_batch_id TEXT,
    released_commit_seq INTEGER
);

CREATE TABLE IF NOT EXISTS ledger_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    code TEXT NOT NULL,
    logical_time_us INTEGER NOT NULL,
    detail_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quota_snapshots (
    batch_id TEXT NOT NULL,
    namespace TEXT NOT NULL,
    cpu_millicores INTEGER NOT NULL,
    memory_mib INTEGER NOT NULL,
    ephemeral_storage_mib INTEGER NOT NULL,
    PRIMARY KEY (batch_id, namespace)
);

CREATE TABLE IF NOT EXISTS batch_balances (
    batch_id TEXT NOT NULL,
    namespace TEXT NOT NULL,
    cpu_millicores INTEGER NOT NULL,
    memory_mib INTEGER NOT NULL,
    ephemeral_storage_mib INTEGER NOT NULL,
    PRIMARY KEY (batch_id, namespace)
);

CREATE INDEX IF NOT EXISTS idx_requests_batch ON requests(batch_id, sequence_no);
CREATE INDEX IF NOT EXISTS idx_occupancies_status ON occupancies(status, namespace);
CREATE INDEX IF NOT EXISTS idx_occupancies_batch ON occupancies(batch_id);
CREATE INDEX IF NOT EXISTS idx_events_batch ON ledger_events(batch_id, event_id);
CREATE INDEX IF NOT EXISTS idx_batches_commit ON batches(commit_seq);
"""


class Ledger:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(
            self.path,
            timeout=30.0,
            isolation_level=None,
        )
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA busy_timeout = 30000")
        if self.path != ":memory:":
            self.connection.execute("PRAGMA journal_mode = WAL")
            self.connection.execute("PRAGMA synchronous = FULL")
        self._initialize_or_validate()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "Ledger":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield self.connection
        except BaseException:
            self.connection.rollback()
            raise
        else:
            self.connection.commit()

    def _initialize_or_validate(self) -> None:
        tables = {
            row[0]
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        user_version = int(self.connection.execute("PRAGMA user_version").fetchone()[0])
        if not tables:
            if user_version not in {0, LEDGER_VERSION}:
                raise BusinessError(
                    E_LEDGER_VERSION,
                    "empty ledger database has an incompatible user_version",
                    details={"expected": LEDGER_VERSION, "found": user_version},
                    exit_code=EXIT_LEDGER_VERSION,
                )
            with self.transaction() as connection:
                connection.executescript(_SCHEMA_SQL)
                connection.execute(
                    "INSERT OR REPLACE INTO ledger_meta(key, value) VALUES ('ledger_version', ?)",
                    (str(LEDGER_VERSION),),
                )
                connection.execute(f"PRAGMA user_version = {LEDGER_VERSION}")
            return

        if "ledger_meta" not in tables:
            raise BusinessError(
                E_LEDGER_VERSION,
                "ledger version marker is missing; refusing to open the database",
                details={"expected": LEDGER_VERSION, "found": None},
                exit_code=EXIT_LEDGER_VERSION,
            )
        row = self.connection.execute(
            "SELECT value FROM ledger_meta WHERE key = 'ledger_version'"
        ).fetchone()
        found: Any = None if row is None else row[0]
        try:
            found_version = int(found)
        except (TypeError, ValueError):
            found_version = None
        if found_version != LEDGER_VERSION or user_version != LEDGER_VERSION:
            raise BusinessError(
                E_LEDGER_VERSION,
                "incompatible ledger version; refusing to read or modify the database",
                details={
                    "expected": LEDGER_VERSION,
                    "found": found,
                    "user_version": user_version,
                },
                exit_code=EXIT_LEDGER_VERSION,
            )

    def recover_running_batches(self) -> list[dict[str, Any]]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT batch_id, logical_time_us, created_at FROM batches "
                "WHERE status = 'running' ORDER BY created_at, batch_id"
            ).fetchall()
            recovered: list[dict[str, Any]] = []
            completed_at = _utc_now_text()
            for row in rows:
                report = {
                    "ok": False,
                    "code": E_BATCH_UNKNOWN,
                    "message": "batch did not commit before process exit; rerun with a new batch_id",
                    "batch_id": row["batch_id"],
                    "status": "unknown",
                    "logical_time": _format_timestamp_us(row["logical_time_us"]),
                    "started_at": row["created_at"],
                    "recovered_at": completed_at,
                }
                connection.execute(
                    "UPDATE batches SET status = 'unknown', completed_at = ?, "
                    "error_code = ?, report_json = ? WHERE batch_id = ? AND status = 'running'",
                    (
                        completed_at,
                        E_BATCH_UNKNOWN,
                        json.dumps(report, ensure_ascii=False),
                        row["batch_id"],
                    ),
                )
                recovered.append(report)
            return recovered

    def existing_request_ids(self, request_ids: Iterable[str]) -> list[str]:
        ids = list(request_ids)
        if not ids:
            return []
        existing: list[str] = []
        chunk_size = 500
        for offset in range(0, len(ids), chunk_size):
            chunk = ids[offset : offset + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = self.connection.execute(
                f"SELECT request_id FROM requests WHERE request_id IN ({placeholders})",
                chunk,
            ).fetchall()
            existing.extend(row[0] for row in rows)
        return existing

    def start_batch(
        self,
        batch_id: str,
        logical_time_us: int,
        input_dir: str,
    ) -> None:
        with self.transaction() as connection:
            exists = connection.execute(
                "SELECT status FROM batches WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
            if exists:
                raise BusinessError(
                    E_BATCH_EXISTS,
                    f"batch_id {batch_id!r} already exists with status {exists['status']!r}; "
                    "use a new batch_id for a rerun",
                    details={"batch_id": batch_id, "status": exists["status"]},
                )
            connection.execute(
                "INSERT INTO batches(batch_id, status, logical_time_us, created_at, input_dir) "
                "VALUES (?, 'running', ?, ?, ?)",
                (batch_id, logical_time_us, _utc_now_text(), input_dir),
            )

    def finalize_without_commit(
        self,
        batch_id: str,
        status: str,
        report: dict[str, Any],
        *,
        signal_name: str | None = None,
    ) -> None:
        with self.transaction() as connection:
            connection.execute(
                "UPDATE batches SET status = ?, completed_at = ?, signal = ?, "
                "error_code = ?, report_json = ? WHERE batch_id = ?",
                (
                    status,
                    _utc_now_text(),
                    signal_name,
                    report.get("code"),
                    json.dumps(report, ensure_ascii=False),
                    batch_id,
                ),
            )

    def next_commit_seq(self, connection: sqlite3.Connection) -> int:
        row = connection.execute(
            "SELECT COALESCE(MAX(commit_seq), 0) + 1 AS next_seq FROM batches"
        ).fetchone()
        return int(row["next_seq"])

    def occupancy_rows(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT o.*, b.commit_seq AS admission_commit_seq
            FROM occupancies o
            JOIN batches b ON b.batch_id = o.batch_id
            WHERE b.status = 'committed'
            ORDER BY b.commit_seq, o.admitted_order, o.request_id
            """
        ).fetchall()
        return [dict(row) for row in rows]

    def batch_row(self, batch_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM batches WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()
        return None if row is None else dict(row)

    def list_batches(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT batch_id, status, commit_seq, logical_time_us, created_at, "
            "completed_at, signal, error_code FROM batches "
            "ORDER BY created_at, batch_id"
        ).fetchall()
        return [dict(row) for row in rows]


def _zero_resources() -> dict[str, int]:
    return {resource: 0 for resource in RESOURCE_ORDER}


def _add_resources(target: dict[str, int], source: Mapping[str, int], sign: int = 1) -> None:
    for resource in RESOURCE_ORDER:
        target[resource] = target.get(resource, 0) + sign * int(source.get(resource, 0))


def _occupancy_resources(row: Mapping[str, Any]) -> dict[str, int]:
    return {resource: int(row.get(resource) or 0) for resource in RESOURCE_ORDER}


def _release_code(previous_status: str | None) -> str:
    if previous_status is None:
        return E_RELEASE_NOT_FOUND
    if previous_status == "active":
        return "OK_RELEASED"
    return E_RELEASE_ALREADY_RELEASED


def _prepare_recovery_effects(
    occupancy_rows: Sequence[Mapping[str, Any]],
    releases: Sequence[ReleaseEvent],
    logical_time_us: int,
    batch_id: str,
) -> tuple[
    dict[str, dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    """Apply timeouts and explicit releases to an in-memory occupancy view."""

    working = {row["request_id"]: dict(row) for row in occupancy_rows}
    timeout_results: list[dict[str, Any]] = []
    release_results: list[dict[str, Any]] = []
    deferred_releases: list[dict[str, Any]] = []

    timeline: list[tuple[int, int, str, str, Mapping[str, Any] | None]] = []
    for row in working.values():
        if (
            row["status"] == "active"
            and row.get("expires_at_us") is not None
            and int(row["expires_at_us"]) <= logical_time_us
        ):
            timeline.append(
                (
                    int(row["expires_at_us"]),
                    1,
                    row["request_id"],
                    "",
                    row,
                )
            )
    for event in releases:
        if event.at_us > logical_time_us:
            deferred_releases.append(
                {
                    "request_id": event.request_id,
                    "source": event.source,
                    "at": _format_timestamp_us(event.at_us),
                    "message": "release time is later than the batch logical time",
                }
            )
            continue
        timeline.append(
            (
                event.at_us,
                0,
                event.request_id,
                event.source,
                None,
            )
        )

    release_by_key = {
        (event.at_us, event.request_id, event.source): event for event in releases
    }
    for at_us, event_type, request_id, source, _candidate in sorted(
        timeline,
        key=lambda item: (item[0], item[1], item[2], item[3]),
    ):
        row = working.get(request_id)
        if event_type == 1:
            if row is None or row["status"] != "active":
                continue
            previous_status = row["status"]
            row["status"] = "expired"
            row["release_reason"] = "timeout"
            row["release_batch_id"] = batch_id
            row["released_at_us"] = logical_time_us
            timeout_results.append(
                {
                    "request_id": request_id,
                    "namespace": row["namespace"],
                    "code": "OK_TIMEOUT",
                    "expired_at": _format_timestamp_us(at_us),
                    "settled_at": _format_timestamp_us(logical_time_us),
                    "previous_status": previous_status,
                    "resources": _occupancy_resources(row),
                }
            )
            continue

        event = release_by_key[(at_us, request_id, source)]
        previous_status = None if row is None else row["status"]
        code = _release_code(previous_status)
        result: dict[str, Any] = {
            "request_id": event.request_id,
            "source": event.source,
            "at": _format_timestamp_us(event.at_us),
            "previous_status": previous_status,
            "code": code,
            "restored": code == "OK_RELEASED",
            "namespace": None if row is None else row["namespace"],
            "resources": _zero_resources(),
        }
        if code == "OK_RELEASED":
            assert row is not None
            row["status"] = "released"
            row["release_reason"] = "explicit"
            row["release_batch_id"] = batch_id
            row["released_at_us"] = event.at_us
            result["resources"] = _occupancy_resources(row)
        release_results.append(result)

    return working, timeout_results, release_results, deferred_releases


def _apply_occupancy_updates(
    connection: sqlite3.Connection,
    original_rows: Sequence[Mapping[str, Any]],
    working: Mapping[str, Mapping[str, Any]],
    commit_seq: int,
) -> None:
    for original in original_rows:
        request_id = original["request_id"]
        current = working[request_id]
        if (
            original["status"] == current["status"]
            and original.get("release_reason") == current.get("release_reason")
            and original.get("release_batch_id") == current.get("release_batch_id")
        ):
            continue
        connection.execute(
            """
            UPDATE occupancies
            SET status = ?, released_at_us = ?, release_reason = ?,
                release_batch_id = ?, released_commit_seq = ?
            WHERE request_id = ?
            """,
            (
                current["status"],
                current.get("released_at_us"),
                current.get("release_reason"),
                current.get("release_batch_id"),
                commit_seq if current["status"] != "active" else None,
                request_id,
            ),
        )


def _insert_event(
    connection: sqlite3.Connection,
    *,
    batch_id: str,
    request_id: str,
    event_type: str,
    code: str,
    logical_time_us: int,
    detail: Mapping[str, Any],
) -> None:
    connection.execute(
        """
        INSERT INTO ledger_events(
            batch_id, request_id, event_type, code, logical_time_us, detail_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            request_id,
            event_type,
            code,
            logical_time_us,
            json.dumps(detail, ensure_ascii=False),
            _utc_now_text(),
        ),
    )


def _initial_cluster_remaining(
    cluster_capacity: Mapping[str, int | None] | None,
) -> dict[str, int | None] | None:
    if cluster_capacity is None:
        return None
    return {
        resource: (
            None
            if cluster_capacity.get(resource) is None
            else int(cluster_capacity[resource])  # type: ignore[arg-type]
        )
        for resource in RESOURCE_ORDER
    }


def _active_rows(working: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        (dict(row) for row in working.values() if row["status"] == "active"),
        key=lambda row: (
            int(row.get("admission_commit_seq") or 0),
            int(row.get("admitted_order") or 0),
            row["request_id"],
        ),
    )


def _simulate_admissions(
    quotas: Mapping[str, Mapping[str, int]],
    cluster_capacity: Mapping[str, int | None] | None,
    requests: Sequence[ResourceRequest],
    working_occupancies: Mapping[str, Mapping[str, Any]],
    batch_id: str,
) -> dict[str, Any]:
    remaining = {
        namespace: {resource: int(values.get(resource, 0)) for resource in RESOURCE_ORDER}
        for namespace, values in quotas.items()
    }
    cluster_remaining = _initial_cluster_remaining(cluster_capacity)
    active = _active_rows(working_occupancies)

    for row in active:
        namespace = row["namespace"]
        if namespace not in remaining:
            remaining[namespace] = _zero_resources()
        _add_resources(remaining[namespace], _occupancy_resources(row), -1)
        if cluster_remaining is not None:
            for resource in RESOURCE_ORDER:
                if cluster_remaining[resource] is not None:
                    cluster_remaining[resource] -= int(row.get(resource) or 0)

    ordered_requests = sorted(
        requests,
        key=lambda request: (
            -request.priority,
            request.submit_time_us,
            request.request_id,
            request.namespace,
        ),
    )
    decisions: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []

    for sequence, request in enumerate(ordered_requests, start=1):
        namespace_remaining = remaining.setdefault(request.namespace, _zero_resources())
        namespace_shortfalls = {
            resource: max(0, request.resources[resource] - namespace_remaining[resource])
            for resource in RESOURCE_ORDER
        }
        cluster_shortfalls = {
            resource: (
                0
                if cluster_remaining is None or cluster_remaining[resource] is None
                else max(0, request.resources[resource] - int(cluster_remaining[resource]))
            )
            for resource in RESOURCE_ORDER
        }
        blocked_resources = [
            resource
            for resource in RESOURCE_ORDER
            if namespace_shortfalls[resource] > 0 or cluster_shortfalls[resource] > 0
        ]
        namespace_blocked = {
            resource for resource in RESOURCE_ORDER if namespace_shortfalls[resource] > 0
        }
        cluster_blocked = {
            resource for resource in RESOURCE_ORDER if cluster_shortfalls[resource] > 0
        }

        if blocked_resources:
            if namespace_blocked and cluster_blocked:
                cause = "namespace_and_cluster_capacity"
            elif namespace_blocked:
                cause = "namespace_quota"
            else:
                cause = "cluster_capacity"
            leading_ids: set[str] = set()
            blockers: list[dict[str, Any]] = []
            for resource in blocked_resources:
                ns_blocked = resource in namespace_blocked
                cluster_dim_blocked = resource in cluster_blocked
                blocker: dict[str, Any] = {
                    "resource": resource,
                    "resource_label": RESOURCE_LABELS[resource],
                    "required": request.resources[resource],
                    "namespace_remaining": namespace_remaining[resource],
                    "namespace_shortfall": namespace_shortfalls[resource],
                    "cluster_remaining": (
                        None if cluster_remaining is None else cluster_remaining[resource]
                    ),
                    "cluster_shortfall": cluster_shortfalls[resource],
                    "causes": [],
                }
                if ns_blocked:
                    blocker["causes"].append("namespace_quota")
                if cluster_dim_blocked:
                    blocker["causes"].append("cluster_capacity")
                blocker["remaining"] = (
                    blocker["namespace_remaining"]
                    if ns_blocked
                    else blocker["cluster_remaining"]
                )
                blocker["gap"] = max(
                    blocker["namespace_shortfall"],
                    blocker["cluster_shortfall"],
                )
                blockers.append(blocker)
                for row in active:
                    if int(row.get(resource) or 0) <= 0:
                        continue
                    if ns_blocked and row["namespace"] == request.namespace:
                        leading_ids.add(row["request_id"])
                    elif cluster_dim_blocked:
                        leading_ids.add(row["request_id"])

            leading = [
                row["request_id"]
                for row in active
                if row["request_id"] in leading_ids
            ]
            decision = {
                "sequence": sequence,
                "request_id": request.request_id,
                "namespace": request.namespace,
                "priority": request.priority,
                "submit_time": _format_timestamp_us(request.submit_time_us),
                "submit_time_us": request.submit_time_us,
                "decision": "rejected",
                "code": "REJECTED",
                "cause": cause,
                "resources": dict(request.resources),
                "blockers": blockers,
                "blocked_dimensions": blocked_resources,
                "blocked_dimension": blocked_resources[0],
                "current_remaining": blockers[0]["remaining"],
                "gap": blockers[0]["gap"],
                "leading_occupancy_count": len(leading),
                "leading_occupancy_request_ids": leading,
                "remaining_after": dict(namespace_remaining),
                "cluster_remaining_after": (
                    None if cluster_remaining is None else dict(cluster_remaining)
                ),
                "source": request.source,
                "batch_id": batch_id,
            }
            decisions.append(decision)
            rejections.append(decision)
            continue

        _add_resources(namespace_remaining, request.resources, -1)
        if cluster_remaining is not None:
            for resource in RESOURCE_ORDER:
                if cluster_remaining[resource] is not None:
                    cluster_remaining[resource] -= request.resources[resource]
        admitted_row = {
            "request_id": request.request_id,
            "batch_id": batch_id,
            "namespace": request.namespace,
            "status": "active",
            "admitted_order": sequence,
            "expires_at_us": request.expires_at_us,
            "admission_commit_seq": None,
        }
        for resource in RESOURCE_ORDER:
            admitted_row[resource] = request.resources[resource]
        active.append(admitted_row)
        decisions.append(
            {
                "sequence": sequence,
                "request_id": request.request_id,
                "namespace": request.namespace,
                "priority": request.priority,
                "submit_time": _format_timestamp_us(request.submit_time_us),
                "submit_time_us": request.submit_time_us,
                "decision": "admitted",
                "code": "ADMITTED",
                "cause": None,
                "resources": dict(request.resources),
                "blockers": [],
                "blocked_dimensions": [],
                "leading_occupancy_count": 0,
                "leading_occupancy_request_ids": [],
                "remaining_after": dict(namespace_remaining),
                "cluster_remaining_after": (
                    None if cluster_remaining is None else dict(cluster_remaining)
                ),
                "source": request.source,
                "batch_id": batch_id,
            }
        )

    return {
        "decision_order": [
            {
                "sequence": decision["sequence"],
                "request_id": decision["request_id"],
                "decision": decision["decision"],
            }
            for decision in decisions
        ],
        "ordinal_map": {
            decision["request_id"]: decision["sequence"] for decision in decisions
        },
        "decisions": decisions,
        "rejections": rejections,
        "remaining": remaining,
        "cluster_remaining": cluster_remaining,
        "active_occupancies": active,
        "admitted_count": len(decisions) - len(rejections),
        "rejected_count": len(rejections),
    }


def _compare_remaining(
    simulated: Mapping[str, Mapping[str, int]],
    ledger_remaining: Mapping[str, Mapping[str, int]],
) -> dict[str, Any]:
    namespaces = sorted(set(simulated) | set(ledger_remaining))
    for namespace in namespaces:
        for resource in RESOURCE_ORDER:
            simulated_value = int(simulated.get(namespace, {}).get(resource, 0))
            ledger_value = int(ledger_remaining.get(namespace, {}).get(resource, 0))
            if simulated_value != ledger_value:
                return {
                    "ok": False,
                    "code": E_LEDGER,
                    "first_mismatch": {
                        "namespace": namespace,
                        "resource": resource,
                        "resource_label": RESOURCE_LABELS[resource],
                        "simulated": simulated_value,
                        "ledger": ledger_value,
                        "difference": ledger_value - simulated_value,
                    },
                    "simulated_remaining": simulated,
                    "ledger_remaining": ledger_remaining,
                }
    return {
        "ok": True,
        "code": "OK",
        "first_mismatch": None,
        "simulated_remaining": simulated,
        "ledger_remaining": ledger_remaining,
    }


def compute_reference_remaining(
    connection: sqlite3.Connection,
    quotas: Mapping[str, Mapping[str, int]],
    target_commit_seq: int,
) -> dict[str, dict[str, int]]:
    """Reconstruct balances using only normalized quotas and ledger occupancy."""

    result = {
        namespace: {resource: int(values.get(resource, 0)) for resource in RESOURCE_ORDER}
        for namespace, values in quotas.items()
    }
    rows = connection.execute(
        """
        SELECT o.namespace,
               SUM(o.cpu_millicores) AS cpu_millicores,
               SUM(o.memory_mib) AS memory_mib,
               SUM(o.ephemeral_storage_mib) AS ephemeral_storage_mib
        FROM occupancies o
        JOIN batches b ON b.batch_id = o.batch_id
        WHERE b.commit_seq <= ?
          AND (o.released_commit_seq IS NULL OR o.released_commit_seq > ?)
        GROUP BY o.namespace
        ORDER BY o.namespace
        """,
        (target_commit_seq, target_commit_seq),
    ).fetchall()
    for row in rows:
        namespace = row["namespace"]
        result.setdefault(namespace, _zero_resources())
        for resource in RESOURCE_ORDER:
            result[namespace][resource] -= int(row[resource] or 0)
    return result


class InterruptController:
    def __init__(self) -> None:
        self.signum: int | None = None
        self.previous_handlers: dict[int, Any] = {}

    def __enter__(self) -> "InterruptController":
        for candidate in (signal.SIGINT, signal.SIGTERM):
            self.previous_handlers[candidate] = signal.getsignal(candidate)
            signal.signal(candidate, self._handler)
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        for candidate, handler in self.previous_handlers.items():
            signal.signal(candidate, handler)

    def _handler(self, signum: int, _frame: Any) -> None:
        self.signum = signum

    def check(self) -> None:
        if self.signum is not None:
            raise InterruptedRun(self.signum)


def _signal_name(signum: int) -> str:
    with contextlib.suppress(ValueError):
        return signal.Signals(signum).name
    return str(signum)


def _failpoint(configured: str | None, point: str) -> None:
    requested = os.environ.get("QUOTA_ADMISSION_FAILPOINT") or configured
    if requested != point:
        return
    os._exit(137)


def _report_files(report: dict[str, Any], report_dir: str | Path) -> None:
    directory = Path(report_dir)
    directory.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(directory / "batch_report.json", report)
    _atomic_write_json(
        directory / "decision_order.json",
        {
            "batch_id": report.get("batch_id"),
            "decision_order": report.get("decision_order", []),
            "ordinal_map": report.get("ordinal_map", {}),
        },
    )
    _atomic_write_json(
        directory / "attribution.json",
        {
            "batch_id": report.get("batch_id"),
            "rejections": report.get("rejections", []),
        },
    )
    _atomic_write_json(
        directory / "reference_check.json",
        report.get("reference_check", {"ok": False, "code": E_LEDGER}),
    )
    _atomic_write_json(
        directory / "remaining.json",
        {
            "batch_id": report.get("batch_id"),
            "remaining": report.get("remaining", {}),
            "reference_remaining": report.get("reference_check", {}).get(
                "ledger_remaining", {}
            ),
        },
    )


def _build_run_report(
    *,
    batch_id: str,
    ledger_path: str,
    bundle: InputBundle,
    simulation: Mapping[str, Any],
    timeout_results: Sequence[Mapping[str, Any]],
    release_results: Sequence[Mapping[str, Any]],
    deferred_releases: Sequence[Mapping[str, Any]],
    recovered_batches: Sequence[Mapping[str, Any]],
    commit_seq: int | None = None,
) -> dict[str, Any]:
    return {
        "ok": True,
        "code": "OK",
        "status": "committed",
        "ledger_version": LEDGER_VERSION,
        "batch_id": batch_id,
        "commit_seq": commit_seq,
        "ledger_path": str(Path(ledger_path).resolve()) if ledger_path != ":memory:" else ledger_path,
        "input_dir": bundle.input_dir,
        "logical_time": _format_timestamp_us(bundle.logical_time_us),
        "logical_time_us": bundle.logical_time_us,
        "decision_order": simulation["decision_order"],
        "ordinal_map": simulation["ordinal_map"],
        "decisions": simulation["decisions"],
        "rejections": simulation["rejections"],
        "attribution": simulation["rejections"],
        "release_results": list(release_results),
        "timeout_results": list(timeout_results),
        "deferred_releases": list(deferred_releases),
        "remaining": simulation["remaining"],
        "cluster_capacity": bundle.cluster_capacity,
        "cluster_remaining": simulation["cluster_remaining"],
        "admitted_count": simulation["admitted_count"],
        "rejected_count": simulation["rejected_count"],
        "ledger_correspondence": {
            "batch_id": batch_id,
            "decision_rows": len(simulation["decisions"]),
            "admitted_occupancy_rows": simulation["admitted_count"],
            "rejected_request_rows": simulation["rejected_count"],
            "request_ids": [
                decision["request_id"] for decision in simulation["decisions"]
            ],
        },
        "duplicate_quota_declarations": bundle.duplicate_quotas,
        "warnings": bundle.warnings,
        "recovered_unknown_batches": list(recovered_batches),
        "reference_check": {
            "ok": False,
            "code": E_LEDGER,
            "first_mismatch": None,
            "message": "not computed yet",
        },
    }


def _insert_decision_rows(
    connection: sqlite3.Connection,
    decisions: Sequence[Mapping[str, Any]],
) -> None:
    created_at = _utc_now_text()
    connection.executemany(
        """
        INSERT INTO requests(
            request_id, batch_id, namespace, priority, submit_time_us, sequence_no,
            decision, cause, reasons_json, expires_at_us, source, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                decision["request_id"],
                decision["batch_id"],
                decision["namespace"],
                decision["priority"],
                decision["submit_time_us"],
                decision["sequence"],
                decision["decision"],
                decision.get("cause"),
                json.dumps(
                    {
                        "blockers": decision.get("blockers", []),
                        "blocked_dimensions": decision.get("blocked_dimensions", []),
                        "leading_occupancy_count": decision.get(
                            "leading_occupancy_count", 0
                        ),
                        "leading_occupancy_request_ids": decision.get(
                            "leading_occupancy_request_ids", []
                        ),
                    },
                    ensure_ascii=False,
                ),
                None,
                decision.get("source"),
                created_at,
            )
            for decision in decisions
        ],
    )


def _insert_current_admissions(
    connection: sqlite3.Connection,
    decisions: Sequence[Mapping[str, Any]],
    requests_by_id: Mapping[str, ResourceRequest],
) -> None:
    connection.executemany(
        """
        INSERT INTO occupancies(
            request_id, batch_id, namespace, cpu_millicores, memory_mib,
            ephemeral_storage_mib, status, admitted_order, expires_at_us,
            released_at_us, release_reason, release_batch_id, released_commit_seq
        ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, NULL, NULL, NULL, NULL)
        """,
        [
            (
                decision["request_id"],
                decision["batch_id"],
                decision["namespace"],
                decision["resources"]["cpu_millicores"],
                decision["resources"]["memory_mib"],
                decision["resources"]["ephemeral_storage_mib"],
                decision["sequence"],
                requests_by_id[decision["request_id"]].expires_at_us,
            )
            for decision in decisions
            if decision["decision"] == "admitted"
        ],
    )
    connection.executemany(
        "UPDATE requests SET expires_at_us = ? WHERE request_id = ?",
        [
            (
                requests_by_id[decision["request_id"]].expires_at_us,
                decision["request_id"],
            )
            for decision in decisions
            if decision["decision"] == "admitted"
        ],
    )


def _insert_quota_snapshots(
    connection: sqlite3.Connection,
    batch_id: str,
    quotas: Mapping[str, Mapping[str, int]],
) -> None:
    connection.executemany(
        """
        INSERT INTO quota_snapshots(
            batch_id, namespace, cpu_millicores, memory_mib, ephemeral_storage_mib
        ) VALUES (?, ?, ?, ?, ?)
        """,
        [
            (
                batch_id,
                namespace,
                values["cpu_millicores"],
                values["memory_mib"],
                values["ephemeral_storage_mib"],
            )
            for namespace, values in sorted(quotas.items())
        ],
    )


def _insert_balances(
    connection: sqlite3.Connection,
    batch_id: str,
    remaining: Mapping[str, Mapping[str, int]],
) -> None:
    connection.executemany(
        """
        INSERT INTO batch_balances(
            batch_id, namespace, cpu_millicores, memory_mib, ephemeral_storage_mib
        ) VALUES (?, ?, ?, ?, ?)
        """,
        [
            (
                batch_id,
                namespace,
                values["cpu_millicores"],
                values["memory_mib"],
                values["ephemeral_storage_mib"],
            )
            for namespace, values in sorted(remaining.items())
        ],
    )


def _insert_recovery_events(
    connection: sqlite3.Connection,
    *,
    batch_id: str,
    logical_time_us: int,
    timeout_results: Sequence[Mapping[str, Any]],
    release_results: Sequence[Mapping[str, Any]],
) -> None:
    for result in timeout_results:
        _insert_event(
            connection,
            batch_id=batch_id,
            request_id=result["request_id"],
            event_type="timeout",
            code=result["code"],
            logical_time_us=logical_time_us,
            detail=result,
        )
    for result in release_results:
        _insert_event(
            connection,
            batch_id=batch_id,
            request_id=result["request_id"],
            event_type="release",
            code=result["code"],
            logical_time_us=logical_time_us,
            detail=result,
        )


def _release_request_files(request_ids: Sequence[str] | None) -> list[ReleaseEvent]:
    if not request_ids:
        return []
    events: list[ReleaseEvent] = []
    for index, request_id in enumerate(request_ids):
        events.append(
            ReleaseEvent(
                request_id=request_id.strip(),
                at_us=0,
                at_raw=0,
                source=f"cli#release{index}",
            )
        )
    return events


def run_batch(
    *,
    input_dir: str | Path,
    ledger_path: str | Path,
    batch_id: str | None = None,
    logical_time: Any = None,
    cli_releases: Sequence[str] = (),
    output: str | Path | None = None,
    report_dir: str | Path | None = None,
    failpoint: str | None = None,
) -> tuple[dict[str, Any], int]:
    selected_batch_id = batch_id or (
        "B-" + dt.datetime.now(tz=dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        + "-" + uuid.uuid4().hex[:8]
    )
    started = False
    finalized = False
    recovered_batches: list[dict[str, Any]] = []
    bundle: InputBundle | None = None

    with FileLock(ledger_path):
        with Ledger(ledger_path) as ledger:
            recovered_batches = ledger.recover_running_batches()
            with InterruptController() as interrupts:
                try:
                    bundle = load_input(input_dir, logical_time_override=logical_time)
                    interrupts.check()
                    existing = ledger.existing_request_ids(
                        request.request_id for request in bundle.requests
                    )
                    if existing:
                        raise BusinessError(
                            E_DUP_REQUEST,
                            "one or more request_id values already exist in the ledger",
                            details={"request_ids": sorted(existing)},
                        )

                    ledger.start_batch(
                        selected_batch_id,
                        bundle.logical_time_us or 0,
                        bundle.input_dir,
                    )
                    started = True
                    _failpoint(failpoint, "after-start")
                    interrupts.check()

                    releases = list(bundle.releases) + _release_request_files(
                        list(cli_releases)
                    )
                    if logical_time is None and cli_releases:
                        bundle.logical_time_us = max(
                            bundle.logical_time_us or 0,
                            max((event.at_us for event in bundle.releases), default=0),
                        )
                    occupancy_rows = ledger.occupancy_rows()
                    working, timeout_results, release_results, deferred = (
                        _prepare_recovery_effects(
                            occupancy_rows,
                            releases,
                            bundle.logical_time_us or 0,
                            selected_batch_id,
                        )
                    )
                    simulation = _simulate_admissions(
                        bundle.quotas,
                        bundle.cluster_capacity,
                        bundle.requests,
                        working,
                        selected_batch_id,
                    )
                    interrupts.check()
                    _failpoint(failpoint, "before-commit")

                    report = _build_run_report(
                        batch_id=selected_batch_id,
                        ledger_path=str(ledger_path),
                        bundle=bundle,
                        simulation=simulation,
                        timeout_results=timeout_results,
                        release_results=release_results,
                        deferred_releases=deferred,
                        recovered_batches=recovered_batches,
                    )
                    requests_by_id = {
                        request.request_id: request for request in bundle.requests
                    }
                    reference: dict[str, Any] | None = None
                    commit_seq: int | None = None
                    try:
                        with ledger.transaction() as connection:
                            commit_seq = ledger.next_commit_seq(connection)
                            _apply_occupancy_updates(
                                connection,
                                occupancy_rows,
                                working,
                                commit_seq,
                            )
                            _insert_current_admissions(
                                connection,
                                simulation["decisions"],
                                requests_by_id,
                            )
                            _insert_decision_rows(connection, simulation["decisions"])
                            _insert_recovery_events(
                                connection,
                                batch_id=selected_batch_id,
                                logical_time_us=bundle.logical_time_us or 0,
                                timeout_results=timeout_results,
                                release_results=release_results,
                            )
                            _insert_quota_snapshots(
                                connection,
                                selected_batch_id,
                                bundle.quotas,
                            )
                            _insert_balances(
                                connection,
                                selected_batch_id,
                                simulation["remaining"],
                            )
                            report["commit_seq"] = commit_seq
                            report["status"] = "committed"
                            connection.execute(
                                """
                                UPDATE batches
                                SET status = 'committed', commit_seq = ?, completed_at = ?,
                                    report_json = ?
                                WHERE batch_id = ?
                                """,
                                (
                                    commit_seq,
                                    _utc_now_text(),
                                    json.dumps(report, ensure_ascii=False),
                                    selected_batch_id,
                                ),
                            )
                            independently_computed = compute_reference_remaining(
                                connection,
                                bundle.quotas,
                                commit_seq,
                            )
                            reference = _compare_remaining(
                                simulation["remaining"],
                                independently_computed,
                            )
                            report["reference_check"] = reference
                            if not reference["ok"]:
                                raise BusinessError(
                                    E_LEDGER,
                                    "independent quota reconstruction does not match simulation",
                                    details={"first_mismatch": reference["first_mismatch"]},
                                    exit_code=EXIT_LEDGER,
                                )
                            connection.execute(
                                "UPDATE batches SET report_json = ? WHERE batch_id = ?",
                                (
                                    json.dumps(report, ensure_ascii=False),
                                    selected_batch_id,
                                ),
                            )
                    except BusinessError as exc:
                        if exc.code == E_LEDGER:
                            failed_report = dict(report)
                            failed_report.update(
                                {
                                    "ok": False,
                                    "code": E_LEDGER,
                                    "status": "failed",
                                    "message": exc.message,
                                    "first_mismatch": (
                                        None
                                        if not isinstance(exc.details, dict)
                                        else exc.details.get("first_mismatch")
                                    ),
                                }
                            )
                            ledger.finalize_without_commit(
                                selected_batch_id,
                                "failed",
                                failed_report,
                            )
                            finalized = True
                        raise
                    assert reference is not None
                    finalized = True
                    final_report = report
                except InterruptedRun as exc:
                    signal_name = _signal_name(exc.signum)
                    interrupted = {
                        "ok": False,
                        "code": E_INTERRUPTED,
                        "status": "interrupted",
                        "batch_id": selected_batch_id,
                        "signal": signal_name,
                        "message": "batch was interrupted and no admissions were committed; "
                        "rerun with a new batch_id",
                        "ledger_committed": False,
                        "recovered_unknown_batches": recovered_batches,
                    }
                    if not started:
                        with contextlib.suppress(Exception):
                            ledger.start_batch(
                                selected_batch_id,
                                (
                                    bundle.logical_time_us
                                    if bundle is not None
                                    else 0
                                )
                                or 0,
                                bundle.input_dir if bundle is not None else str(input_dir),
                            )
                            started = True
                    if started:
                        ledger.finalize_without_commit(
                            selected_batch_id,
                            "interrupted",
                            interrupted,
                            signal_name=signal_name,
                        )
                        finalized = True
                        if report_dir:
                            _report_files(interrupted, report_dir)
                        if output:
                            _atomic_write_json(output, interrupted)
                    return interrupted, EXIT_INTERRUPTED
                except BusinessError as exc:
                    if started and not finalized:
                        failed_report = {
                            "ok": False,
                            "code": exc.code,
                            "status": "failed",
                            "batch_id": selected_batch_id,
                            "message": exc.message,
                            "recovered_unknown_batches": recovered_batches,
                        }
                        with contextlib.suppress(Exception):
                            ledger.finalize_without_commit(
                                selected_batch_id,
                                "failed",
                                failed_report,
                            )
                    raise
                except BaseException as exc:
                    if started and not finalized:
                        failed_report = {
                            "ok": False,
                            "code": E_INTERNAL,
                            "status": "failed",
                            "batch_id": selected_batch_id,
                            "message": str(exc),
                            "exception_type": type(exc).__name__,
                            "recovered_unknown_batches": recovered_batches,
                        }
                        with contextlib.suppress(Exception):
                            ledger.finalize_without_commit(
                                selected_batch_id,
                                "failed",
                                failed_report,
                            )
                    raise

    assert final_report is not None
    if report_dir:
        _report_files(final_report, report_dir)
    if output:
        _atomic_write_json(output, final_report)
    return final_report, EXIT_OK


def _active_usage_by_namespace(
    working: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, int]]:
    usage: dict[str, dict[str, int]] = {}
    for row in working.values():
        if row["status"] != "active":
            continue
        namespace = row["namespace"]
        target = usage.setdefault(namespace, _zero_resources())
        _add_resources(target, _occupancy_resources(row), 1)
    return usage


def release_batch(
    *,
    ledger_path: str | Path,
    request_ids: Sequence[str],
    batch_id: str | None = None,
    logical_time: Any = None,
    output: str | Path | None = None,
    report_dir: str | Path | None = None,
    failpoint: str | None = None,
) -> tuple[dict[str, Any], int]:
    selected_batch_id = batch_id or (
        "R-" + dt.datetime.now(tz=dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        + "-" + uuid.uuid4().hex[:8]
    )
    if not request_ids:
        raise BusinessError(E_INPUT, "at least one --request-id is required")
    logical_us = (
        _parse_timestamp_us(logical_time, field_name="--logical-time")
        if logical_time is not None
        else 0
    )
    releases = [
        ReleaseEvent(
            request_id=request_id,
            at_us=logical_us,
            at_raw=logical_time if logical_time is not None else 0,
            source=f"cli#release{index}",
        )
        for index, request_id in enumerate(request_ids)
    ]
    recovered_batches: list[dict[str, Any]] = []
    started = False
    finalized = False

    with FileLock(ledger_path):
        with Ledger(ledger_path) as ledger:
            recovered_batches = ledger.recover_running_batches()
            with InterruptController() as interrupts:
                try:
                    ledger.start_batch(selected_batch_id, logical_us, "")
                    started = True
                    _failpoint(failpoint, "after-start")
                    interrupts.check()
                    occupancy_rows = ledger.occupancy_rows()
                    working, timeout_results, release_results, deferred = (
                        _prepare_recovery_effects(
                            occupancy_rows,
                            releases,
                            logical_us,
                            selected_batch_id,
                        )
                    )
                    interrupts.check()
                    _failpoint(failpoint, "before-commit")
                    report: dict[str, Any] = {
                        "ok": True,
                        "code": "OK",
                        "status": "committed",
                        "ledger_version": LEDGER_VERSION,
                        "batch_id": selected_batch_id,
                        "ledger_path": (
                            str(Path(ledger_path).resolve())
                            if str(ledger_path) != ":memory:"
                            else str(ledger_path)
                        ),
                        "logical_time": _format_timestamp_us(logical_us),
                        "release_results": release_results,
                        "timeout_results": timeout_results,
                        "deferred_releases": deferred,
                        "active_usage": _active_usage_by_namespace(working),
                        "recovered_unknown_batches": recovered_batches,
                        "reference_check": {
                            "ok": True,
                            "code": "NOT_APPLICABLE",
                            "message": "release-only batch has no quota simulation",
                        },
                    }
                    with ledger.transaction() as connection:
                        commit_seq = ledger.next_commit_seq(connection)
                        _apply_occupancy_updates(
                            connection,
                            occupancy_rows,
                            working,
                            commit_seq,
                        )
                        _insert_recovery_events(
                            connection,
                            batch_id=selected_batch_id,
                            logical_time_us=logical_us,
                            timeout_results=timeout_results,
                            release_results=release_results,
                        )
                        report["commit_seq"] = commit_seq
                        connection.execute(
                            """
                            UPDATE batches
                            SET status = 'committed', commit_seq = ?, completed_at = ?,
                                report_json = ?
                            WHERE batch_id = ?
                            """,
                            (
                                commit_seq,
                                _utc_now_text(),
                                json.dumps(report, ensure_ascii=False),
                                selected_batch_id,
                            ),
                        )
                    finalized = True
                except InterruptedRun as exc:
                    signal_name = _signal_name(exc.signum)
                    interrupted = {
                        "ok": False,
                        "code": E_INTERRUPTED,
                        "status": "interrupted",
                        "batch_id": selected_batch_id,
                        "signal": signal_name,
                        "message": "release batch was interrupted; rerun with a new batch_id",
                        "ledger_committed": False,
                        "recovered_unknown_batches": recovered_batches,
                    }
                    if started:
                        ledger.finalize_without_commit(
                            selected_batch_id,
                            "interrupted",
                            interrupted,
                            signal_name=signal_name,
                        )
                        finalized = True
                    if report_dir:
                        _report_files(interrupted, report_dir)
                    if output:
                        _atomic_write_json(output, interrupted)
                    return interrupted, EXIT_INTERRUPTED
                except BusinessError as exc:
                    if started and not finalized:
                        failed_report = {
                            "ok": False,
                            "code": exc.code,
                            "status": "failed",
                            "batch_id": selected_batch_id,
                            "message": exc.message,
                            "recovered_unknown_batches": recovered_batches,
                        }
                        with contextlib.suppress(Exception):
                            ledger.finalize_without_commit(
                                selected_batch_id,
                                "failed",
                                failed_report,
                            )
                    raise
                except BaseException as exc:
                    if started and not finalized:
                        failed_report = {
                            "ok": False,
                            "code": E_INTERNAL,
                            "status": "failed",
                            "batch_id": selected_batch_id,
                            "message": str(exc),
                            "exception_type": type(exc).__name__,
                            "recovered_unknown_batches": recovered_batches,
                        }
                        with contextlib.suppress(Exception):
                            ledger.finalize_without_commit(
                                selected_batch_id,
                                "failed",
                                failed_report,
                            )
                    raise

    if report_dir:
        _report_files(report, report_dir)
    if output:
        _atomic_write_json(output, report)
    return report, EXIT_OK


def _load_stored_balances(
    connection: sqlite3.Connection,
    batch_id: str,
) -> dict[str, dict[str, int]]:
    rows = connection.execute(
        "SELECT * FROM batch_balances WHERE batch_id = ? ORDER BY namespace",
        (batch_id,),
    ).fetchall()
    return {
        row["namespace"]: {
            resource: int(row[resource]) for resource in RESOURCE_ORDER
        }
        for row in rows
    }


def _compare_decision_ledger(
    connection: sqlite3.Connection,
    batch_id: str,
    report: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if report is None:
        return {
            "kind": "missing_report",
            "batch_id": batch_id,
        }
    report_decisions = report.get("decisions")
    if not isinstance(report_decisions, list):
        return {"kind": "missing_report_decisions", "batch_id": batch_id}
    rows = connection.execute(
        "SELECT request_id, sequence_no, decision, cause FROM requests "
        "WHERE batch_id = ? ORDER BY sequence_no, request_id",
        (batch_id,),
    ).fetchall()
    ledger_by_id = {row["request_id"]: dict(row) for row in rows}
    report_by_id = {
        item.get("request_id"): item
        for item in report_decisions
        if isinstance(item, Mapping)
    }
    if len(report_by_id) != len(report_decisions) or set(report_by_id) != set(ledger_by_id):
        return {
            "kind": "decision_ledger_membership",
            "batch_id": batch_id,
            "report_request_ids": sorted(str(item) for item in report_by_id),
            "ledger_request_ids": sorted(ledger_by_id),
        }
    for decision in sorted(
        report_decisions,
        key=lambda item: (int(item.get("sequence", 0)), str(item.get("request_id"))),
    ):
        request_id = str(decision.get("request_id"))
        ledger_row = ledger_by_id[request_id]
        if (
            int(decision.get("sequence", -1)) != int(ledger_row["sequence_no"])
            or decision.get("decision") != ledger_row["decision"]
            or decision.get("cause") != ledger_row["cause"]
        ):
            return {
                "kind": "decision_ledger_row",
                "batch_id": batch_id,
                "request_id": request_id,
                "report": {
                    "sequence": decision.get("sequence"),
                    "decision": decision.get("decision"),
                    "cause": decision.get("cause"),
                },
                "ledger": ledger_row,
            }
    return None


def _compare_occupancy_ledger(
    connection: sqlite3.Connection,
    batch_id: str,
    report: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if report is None or not isinstance(report.get("decisions"), list):
        return {"kind": "missing_report_decisions", "batch_id": batch_id}
    expected = {
        item["request_id"]: item
        for item in report["decisions"]
        if isinstance(item, Mapping) and item.get("decision") == "admitted"
    }
    rows = connection.execute(
        "SELECT * FROM occupancies WHERE batch_id = ? ORDER BY admitted_order, request_id",
        (batch_id,),
    ).fetchall()
    ledger = {row["request_id"]: dict(row) for row in rows}
    if set(expected) != set(ledger):
        return {
            "kind": "occupancy_ledger_membership",
            "batch_id": batch_id,
            "report_request_ids": sorted(expected),
            "ledger_request_ids": sorted(ledger),
        }
    for request_id, decision in expected.items():
        row = ledger[request_id]
        resources = decision.get("resources", {})
        for resource in RESOURCE_ORDER:
            if int(resources.get(resource, 0)) != int(row[resource]):
                return {
                    "kind": "occupancy_ledger_row",
                    "batch_id": batch_id,
                    "request_id": request_id,
                    "resource": resource,
                    "report": int(resources.get(resource, 0)),
                    "ledger": int(row[resource]),
                }
        if decision.get("namespace") != row["namespace"]:
            return {
                "kind": "occupancy_ledger_row",
                "batch_id": batch_id,
                "request_id": request_id,
                "field": "namespace",
                "report": decision.get("namespace"),
                "ledger": row["namespace"],
            }
    return None


def verify_batch(
    *,
    input_dir: str | Path,
    ledger_path: str | Path,
    batch_id: str,
    logical_time: Any = None,
) -> tuple[dict[str, Any], int]:
    with FileLock(ledger_path):
        with Ledger(ledger_path) as ledger:
            recovered_batches = ledger.recover_running_batches()
            batch = ledger.batch_row(batch_id)
            if batch is None:
                raise BusinessError(
                    E_INPUT,
                    f"batch_id {batch_id!r} does not exist",
                    details={"batch_id": batch_id},
                )
            if batch["status"] != "committed" or batch["commit_seq"] is None:
                raise BusinessError(
                    E_BATCH_UNKNOWN,
                    f"batch {batch_id!r} is not committed and cannot be verified",
                    details={
                        "batch_id": batch_id,
                        "status": batch["status"],
                        "recovered_unknown_batches": recovered_batches,
                    },
                )
            bundle = load_input(input_dir, logical_time_override=logical_time)
            reference = compute_reference_remaining(
                ledger.connection,
                bundle.quotas,
                int(batch["commit_seq"]),
            )
            stored = _load_stored_balances(ledger.connection, batch_id)
            comparison = _compare_remaining(stored, reference)
            stored_report: dict[str, Any] | None = None
            if batch.get("report_json"):
                try:
                    parsed_report = json.loads(batch["report_json"])
                    if isinstance(parsed_report, dict):
                        stored_report = parsed_report
                except json.JSONDecodeError:
                    stored_report = None
            decision_mismatch = _compare_decision_ledger(
                ledger.connection,
                batch_id,
                stored_report,
            )
            occupancy_mismatch = _compare_occupancy_ledger(
                ledger.connection,
                batch_id,
                stored_report,
            )
            report: dict[str, Any] = {
                "ok": (
                    comparison["ok"]
                    and decision_mismatch is None
                    and occupancy_mismatch is None
                ),
                "code": (
                    "OK"
                    if comparison["ok"]
                    and decision_mismatch is None
                    and occupancy_mismatch is None
                    else E_LEDGER
                ),
                "ledger_version": LEDGER_VERSION,
                "batch_id": batch_id,
                "commit_seq": batch["commit_seq"],
                "reference_check": comparison,
                "decision_ledger_check": {
                    "ok": decision_mismatch is None,
                    "first_mismatch": decision_mismatch,
                },
                "occupancy_ledger_check": {
                    "ok": occupancy_mismatch is None,
                    "first_mismatch": occupancy_mismatch,
                },
                "quota_sources": bundle.quota_sources,
                "recovered_unknown_batches": recovered_batches,
            }
            if not report["ok"]:
                if not comparison["ok"]:
                    report["first_mismatch"] = comparison["first_mismatch"]
                elif decision_mismatch is not None:
                    report["first_mismatch"] = decision_mismatch
                else:
                    report["first_mismatch"] = occupancy_mismatch
                return report, EXIT_LEDGER
            return report, EXIT_OK


def show_batch(
    *,
    ledger_path: str | Path,
    batch_id: str,
) -> tuple[dict[str, Any], int]:
    with FileLock(ledger_path):
        with Ledger(ledger_path) as ledger:
            recovered_batches = ledger.recover_running_batches()
            batch = ledger.batch_row(batch_id)
            if batch is None:
                raise BusinessError(
                    E_INPUT,
                    f"batch_id {batch_id!r} does not exist",
                    details={"batch_id": batch_id},
                )
            if batch.get("report_json"):
                try:
                    stored = json.loads(batch["report_json"])
                except json.JSONDecodeError:
                    stored = None
                if isinstance(stored, dict):
                    stored["ledger_status"] = batch["status"]
                    stored["ledger_commit_seq"] = batch["commit_seq"]
                    stored["recovered_unknown_batches"] = recovered_batches
                    return stored, EXIT_OK if batch["status"] == "committed" else EXIT_BUSINESS
            report = {
                "ok": False,
                "code": E_BATCH_UNKNOWN,
                "batch_id": batch_id,
                "status": batch["status"],
                "message": "batch has no complete report; rerun it with a new batch_id",
                "recovered_unknown_batches": recovered_batches,
            }
            return report, EXIT_BUSINESS


def recover_ledger(
    *,
    ledger_path: str | Path,
) -> tuple[dict[str, Any], int]:
    with FileLock(ledger_path):
        with Ledger(ledger_path) as ledger:
            recovered = ledger.recover_running_batches()
            return {
                "ok": True,
                "code": "OK",
                "ledger_version": LEDGER_VERSION,
                "recovered_unknown_batches": recovered,
                "batches": ledger.list_batches(),
            }, EXIT_OK


def list_ledger_batches(
    *,
    ledger_path: str | Path,
) -> tuple[dict[str, Any], int]:
    with FileLock(ledger_path):
        with Ledger(ledger_path) as ledger:
            recovered = ledger.recover_running_batches()
            return {
                "ok": True,
                "code": "OK",
                "ledger_version": LEDGER_VERSION,
                "batches": ledger.list_batches(),
                "recovered_unknown_batches": recovered,
            }, EXIT_OK


def _add_common_output_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--output", help="also write the JSON report to this path")
    parser.add_argument("--report-dir", help="write split audit reports into this directory")


def _add_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", "--input-dir", dest="input")
    parser.add_argument(
        "input_pos",
        nargs="?",
        metavar="INPUT",
        help="input directory (equivalent to --input)",
    )
    parser.add_argument("--ledger", "--ledger-path", dest="ledger", required=True)
    parser.add_argument("--batch-id", dest="batch_id")
    parser.add_argument("--logical-time", dest="logical_time")
    parser.add_argument(
        "--release",
        action="append",
        default=[],
        help="release this request_id at the batch logical time (repeatable)",
    )
    parser.add_argument(
        "--failpoint",
        choices=("after-start", "before-commit"),
        help="test-only hard-exit hook used to exercise crash recovery",
    )
    _add_common_output_arguments(parser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic quota admission with a crash-safe SQLite ledger"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run",
        aliases=("admit",),
        help="parse an input directory, decide a batch, and commit its ledger",
    )
    _add_run_arguments(run_parser)

    release_parser = subparsers.add_parser(
        "release",
        help="release existing occupancy records as one atomic batch",
    )
    release_parser.add_argument("--ledger", "--ledger-path", dest="ledger", required=True)
    release_parser.add_argument(
        "--request-id",
        "--release",
        dest="request_ids",
        action="append",
        required=True,
    )
    release_parser.add_argument("--batch-id", dest="batch_id")
    release_parser.add_argument("--logical-time", dest="logical_time")
    release_parser.add_argument(
        "--failpoint",
        choices=("after-start", "before-commit"),
    )
    _add_common_output_arguments(release_parser)

    recover_parser = subparsers.add_parser(
        "recover",
        help="mark previously running batches as unknown",
    )
    recover_parser.add_argument("--ledger", "--ledger-path", dest="ledger", required=True)
    _add_common_output_arguments(recover_parser)

    verify_parser = subparsers.add_parser(
        "verify",
        help="independently reconstruct balances from input quotas and ledger occupancy",
    )
    verify_parser.add_argument("--input", "--input-dir", dest="input")
    verify_parser.add_argument(
        "input_pos",
        nargs="?",
        metavar="INPUT",
        help="input directory (equivalent to --input)",
    )
    verify_parser.add_argument("--ledger", "--ledger-path", dest="ledger", required=True)
    verify_parser.add_argument("--batch-id", dest="batch_id", required=True)
    verify_parser.add_argument("--logical-time", dest="logical_time")
    _add_common_output_arguments(verify_parser)

    show_parser = subparsers.add_parser(
        "show",
        aliases=("inspect",),
        help="show the report committed for one batch",
    )
    show_parser.add_argument("--ledger", "--ledger-path", dest="ledger", required=True)
    show_parser.add_argument("--batch-id", dest="batch_id", required=True)
    _add_common_output_arguments(show_parser)

    list_parser = subparsers.add_parser(
        "list-batches",
        aliases=("ls",),
        help="list ledger batches and recover interrupted running markers",
    )
    list_parser.add_argument("--ledger", "--ledger-path", dest="ledger", required=True)
    _add_common_output_arguments(list_parser)
    return parser


def _emit(report: Mapping[str, Any], output: str | Path | None = None) -> None:
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if output:
        _atomic_write_json(output, report)


def main(argv: Sequence[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    commands = {
        "run",
        "admit",
        "release",
        "recover",
        "verify",
        "show",
        "inspect",
        "list-batches",
        "ls",
        "-h",
        "--help",
    }
    if raw_args and raw_args[0] not in commands:
        raw_args.insert(0, "run")
    parser = build_parser()
    if not raw_args:
        parser.print_help(sys.stderr)
        return EXIT_BUSINESS
    args = parser.parse_args(raw_args)
    input_dir = None
    if args.command in {
        "run",
        "admit",
        "verify",
    }:
        input_dir = getattr(args, "input", None) or getattr(args, "input_pos", None)
        if not input_dir:
            parser.error(f"{args.command} requires --input or an INPUT directory")

    try:
        if args.command in {"run", "admit"}:
            report, exit_code = run_batch(
                input_dir=input_dir,
                ledger_path=args.ledger,
                batch_id=args.batch_id,
                logical_time=args.logical_time,
                cli_releases=args.release,
                output=args.output,
                report_dir=args.report_dir,
                failpoint=args.failpoint,
            )
        elif args.command == "release":
            report, exit_code = release_batch(
                ledger_path=args.ledger,
                request_ids=args.request_ids,
                batch_id=args.batch_id,
                logical_time=args.logical_time,
                output=args.output,
                report_dir=args.report_dir,
                failpoint=args.failpoint,
            )
        elif args.command == "recover":
            report, exit_code = recover_ledger(ledger_path=args.ledger)
        elif args.command == "verify":
            report, exit_code = verify_batch(
                input_dir=input_dir,
                ledger_path=args.ledger,
                batch_id=args.batch_id,
                logical_time=args.logical_time,
            )
        elif args.command in {"show", "inspect"}:
            report, exit_code = show_batch(
                ledger_path=args.ledger,
                batch_id=args.batch_id,
            )
        elif args.command in {"list-batches", "ls"}:
            report, exit_code = list_ledger_batches(ledger_path=args.ledger)
        else:
            raise BusinessError(E_INTERNAL, f"unsupported command {args.command!r}")
    except BusinessError as exc:
        report = exc.as_report()
        _emit(report, getattr(args, "output", None))
        return exc.exit_code
    except KeyboardInterrupt:
        report = {
            "ok": False,
            "code": E_INTERRUPTED,
            "message": "interrupted before a batch report could be committed",
        }
        _emit(report, getattr(args, "output", None))
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001 - CLI must always return structured JSON
        report = {
            "ok": False,
            "code": E_INTERNAL,
            "message": str(exc),
            "exception_type": type(exc).__name__,
        }
        _emit(report, getattr(args, "output", None))
        return 70

    _emit(report, getattr(args, "output", None))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
