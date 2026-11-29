"""Deterministic catalog, request-stream and event generation."""

from __future__ import annotations

import hashlib
import random
from typing import Any, Iterable

from .catalog import Catalog, build_catalog
from .request_model import Request


def stable_u64(*parts: object) -> int:
    """Create a process-independent deterministic seed from named parts."""

    payload = "\x1f".join(str(part) for part in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")


def stable_rng(*parts: object) -> random.Random:
    return random.Random(stable_u64(*parts))


def _jitter(rng: random.Random, value: int, percent: int = 6) -> int:
    delta = max(1, value * percent // 100)
    return value + rng.randint(-delta, delta)


_SHARED_LAYERS = (
    {
        "group": "shared.embedding",
        "shape": [384, 256],
        "activation_peak_bytes": 640_000,
        "depends_on": [],
    },
    {
        "group": "shared.normalizer",
        "shape": [256],
        "activation_peak_bytes": 70_000,
        "depends_on": ["shared.embedding"],
    },
    {
        "group": "shared.temporal_encoder",
        "shape": [256, 256],
        "activation_peak_bytes": 400_000,
        "depends_on": ["shared.normalizer"],
    },
    {
        "group": "shared.categorical_encoder",
        "shape": [320, 320],
        "activation_peak_bytes": 360_000,
        "depends_on": ["shared.normalizer"],
    },
    {
        "group": "shared.schema_attention",
        "shape": [384, 192],
        "activation_peak_bytes": 320_000,
        "depends_on": ["shared.normalizer"],
    },
)

_VERSION_SPECS = (
    {
        "version": "v1",
        "domains": ["population", "transport"],
        "deadline_priority": {"1": 1, "2": 2, "3": 3},
        "shared": [
            "shared.embedding",
            "shared.normalizer",
            "shared.temporal_encoder",
            "shared.schema_attention",
        ],
        "private": {
            "group": "v1.private.quality_head",
            "shape": [256, 128],
            "activation_peak_bytes": 120_000,
            "depends_on": [
                "shared.temporal_encoder",
                "shared.schema_attention",
            ],
        },
    },
    {
        "version": "v2",
        "domains": ["transport", "enterprise"],
        "deadline_priority": {"1": 2, "2": 1, "3": 2},
        "shared": [
            "shared.embedding",
            "shared.normalizer",
            "shared.categorical_encoder",
        ],
        "private": {
            "group": "v2.private.entity_resolver",
            "shape": [320, 192],
            "activation_peak_bytes": 160_000,
            "depends_on": ["shared.categorical_encoder"],
        },
    },
    {
        "version": "v3",
        "domains": ["population", "enterprise"],
        "deadline_priority": {"1": 3, "2": 3, "3": 1},
        "shared": [
            "shared.embedding",
            "shared.normalizer",
            "shared.categorical_encoder",
            "shared.schema_attention",
        ],
        "private": {
            "group": "v3.private.label_policy",
            "shape": [192, 256],
            "activation_peak_bytes": 140_000,
            "depends_on": [
                "shared.categorical_encoder",
                "shared.schema_attention",
            ],
        },
    },
)

_DATASETS = {
    "population": (
        "resident_registry",
        "public_service_roster",
        "housing_support_index",
    ),
    "transport": (
        "transit_flow",
        "road_incident",
        "parking_capacity",
    ),
    "enterprise": (
        "business_license",
        "tax_credit_profile",
        "supply_chain_registry",
    ),
}

_FIELDS = {
    "population": (
        "resident_id",
        "district_code",
        "service_type",
        "age_band",
        "household_status",
        "update_time",
    ),
    "transport": (
        "route_id",
        "zone_code",
        "event_type",
        "vehicle_class",
        "flow_count",
        "observed_at",
    ),
    "enterprise": (
        "credit_code",
        "industry_code",
        "region_code",
        "license_status",
        "employee_band",
        "filing_date",
    ),
}


def generate_raw_catalog(
    seed: int,
    device_memory_bytes: int | None = None,
    shared_slot_capacity: int = 5,
) -> dict[str, Any]:
    """Generate a deterministic three-version catalog."""

    if device_memory_bytes is None:
        device_memory_bytes = 12 * 1024 * 1024

    shared_by_id: dict[str, dict[str, Any]] = {}
    for layer_spec in _SHARED_LAYERS:
        group_id = layer_spec["group"]
        rng = stable_rng(seed, "catalog", "shared", group_id)
        shared_by_id[group_id] = {
            "group": group_id,
            "kind": "shared",
            "shape": list(layer_spec["shape"]),
            "dtype_bytes": 2,
            "activation_peak_bytes": _jitter(
                rng, int(layer_spec["activation_peak_bytes"]), 4
            ),
            "depends_on": list(layer_spec["depends_on"]),
        }

    versions_raw: list[dict[str, Any]] = []
    for spec in _VERSION_SPECS:
        layers: list[dict[str, Any]] = []
        for group_id in spec["shared"]:
            layers.append(dict(shared_by_id[group_id]))
        private_spec = spec["private"]
        rng = stable_rng(seed, "catalog", "private", private_spec["group"])
        layers.append(
            {
                "group": private_spec["group"],
                "kind": "private",
                "shape": list(private_spec["shape"]),
                "dtype_bytes": 2,
                "activation_peak_bytes": _jitter(
                    rng, int(private_spec["activation_peak_bytes"]), 4
                ),
                "depends_on": list(private_spec["depends_on"]),
            }
        )
        versions_raw.append(
            {
                "version": spec["version"],
                "display_name": f"市政校验模型 {spec['version']}",
                "domains": list(spec["domains"]),
                "deadline_priority": dict(spec["deadline_priority"]),
                "layers": layers,
            }
        )

    floor_rng = stable_rng(seed, "catalog", "floors")
    base_floor = 2 * 1024 * 1024
    return {
        "schema_version": 1,
        "catalog_seed": seed,
        "device_memory_bytes": int(device_memory_bytes),
        "shared_slot_capacity": int(shared_slot_capacity),
        "reference_input_length": 128,
        "floor_quotas": {
            domain: _jitter(floor_rng, base_floor, 2)
            for domain in ("population", "transport", "enterprise")
        },
        "versions": versions_raw,
    }


def generate_catalog(
    seed: int,
    device_memory_bytes: int | None = None,
    shared_slot_capacity: int = 5,
) -> tuple[dict[str, Any], Catalog]:
    raw = generate_raw_catalog(seed, device_memory_bytes, shared_slot_capacity)
    return raw, build_catalog(raw, source_seed=seed)


def _field_digest(fields: Iterable[str]) -> str:
    canonical = "|".join(sorted(fields))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def _generate_one_request(
    rng: random.Random,
    ordinal: int,
    arrival_time: int,
    domain: str,
    request_id: str,
    origin: str,
) -> dict[str, Any]:
    datasets = _DATASETS[domain]
    fields = _FIELDS[domain]
    dataset_id = f"{domain}.{rng.choice(datasets)}"
    field_count = rng.randint(3, min(5, len(fields)))
    chosen_fields = sorted(rng.sample(fields, field_count))
    input_length = rng.randint(64, 384)
    expected_output_length = rng.randint(1, 24)
    deadline_level = rng.choices((1, 2, 3), weights=(2, 3, 2), k=1)[0]
    urgency_slack = {3: 2, 2: 3, 1: 4}[deadline_level]
    return {
        "request_id": request_id,
        "domain": domain,
        "dataset_id": dataset_id,
        "field_digest": _field_digest(chosen_fields),
        "input_length": input_length,
        "arrival_time": arrival_time,
        "expected_output_length": expected_output_length,
        "deadline_level": deadline_level,
        "deadline_time": arrival_time + urgency_slack,
        "origin": origin,
        "_ordinal": ordinal,
    }


def generate_requests(
    seed: int,
    request_count: int = 36,
    time_horizon: int = 10,
) -> list[Request]:
    """Generate a deterministic request stream independent of external data."""

    if request_count <= 0:
        raise ValueError("request_count 必须为正整数")
    if time_horizon <= 0:
        raise ValueError("time_horizon 必须为正整数")
    rng = stable_rng(seed, "requests", request_count, time_horizon)
    domains = tuple(_DATASETS)
    provisional: list[dict[str, Any]] = []
    for ordinal in range(request_count):
        arrival_time = rng.randrange(time_horizon)
        domain = rng.choice(domains)
        provisional.append(
            _generate_one_request(
                rng,
                ordinal=ordinal,
                arrival_time=arrival_time,
                domain=domain,
                request_id=f"TMP-{ordinal:04d}",
                origin="stream",
            )
        )

    provisional.sort(
        key=lambda item: (
            item["arrival_time"],
            -item["deadline_level"],
            item["_ordinal"],
        )
    )
    requests: list[Request] = []
    for index, item in enumerate(provisional, start=1):
        item["request_id"] = f"REQ-{index:04d}"
        item.pop("_ordinal", None)
        requests.append(
            Request(
                request_id=item["request_id"],
                domain=item["domain"],
                dataset_id=item["dataset_id"],
                field_digest=item["field_digest"],
                input_length=item["input_length"],
                arrival_time=item["arrival_time"],
                expected_output_length=item["expected_output_length"],
                deadline_level=item["deadline_level"],
                deadline_time=item["deadline_time"],
                origin=item["origin"],
            )
        )
    return requests


def generate_peak_requests(
    seed: int,
    event_id: str,
    time: int,
    domain: str,
    count: int,
) -> list[Request]:
    if domain not in _DATASETS:
        raise ValueError(f"未知数据域: {domain}")
    if count <= 0:
        raise ValueError("高峰事件 count 必须为正整数")
    rng = stable_rng(seed, "peak", event_id, time, domain, count)
    event_token = hashlib.sha256(
        f"{seed}|{event_id}|{time}|{domain}|{count}".encode("utf-8")
    ).hexdigest()[:8].upper()
    requests: list[Request] = []
    for index in range(count):
        raw = _generate_one_request(
            rng,
            ordinal=index,
            arrival_time=time,
            domain=domain,
            request_id=f"REQ-P{event_token}-{index + 1:02d}",
            origin=f"peak:{event_id}",
        )
        raw.pop("_ordinal", None)
        requests.append(
            Request(
                request_id=raw["request_id"],
                domain=raw["domain"],
                dataset_id=raw["dataset_id"],
                field_digest=raw["field_digest"],
                input_length=raw["input_length"],
                arrival_time=raw["arrival_time"],
                expected_output_length=raw["expected_output_length"],
                deadline_level=raw["deadline_level"],
                deadline_time=raw["deadline_time"],
                origin=raw["origin"],
            )
        )
    return requests


def make_switch_event(
    event_id: str, time: int, domain: str, version: str, order: int = 10
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "kind": "version_switch",
        "time": int(time),
        "order": int(order),
        "domain": domain,
        "version": version,
    }


def make_peak_event(
    event_id: str,
    time: int,
    domain: str,
    count: int,
    order: int = 20,
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "kind": "request_peak",
        "time": int(time),
        "order": int(order),
        "domain": domain,
        "count": int(count),
    }


def validate_events(
    events: Iterable[dict[str, Any]], catalog: Catalog | None = None
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in events:
        if not isinstance(raw, dict):
            raise ValueError("事件必须为对象")
        event_id = raw.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            raise ValueError("事件必须具有 event_id")
        if event_id in seen_ids:
            raise ValueError(f"事件标识重复: {event_id}")
        seen_ids.add(event_id)
        kind = raw.get("kind")
        if kind not in {"version_switch", "request_peak"}:
            raise ValueError(f"未知事件类型: {kind}")
        event = dict(raw)
        event["time"] = int(raw.get("time", 0))
        event["order"] = int(raw.get("order", 10 if kind == "version_switch" else 20))
        if event["time"] < 0:
            raise ValueError("事件 time 不得为负")
        if kind == "request_peak":
            count = int(raw.get("count", 0))
            if count <= 0:
                raise ValueError("request_peak.count 必须为正整数")
            event["count"] = count
        if catalog is not None:
            domain = event.get("domain")
            if domain not in catalog.domains:
                raise ValueError(f"事件引用未知数据域: {domain}")
            if kind == "version_switch":
                version_id = event.get("version")
                if version_id not in catalog.versions:
                    raise ValueError(f"事件引用未知模型版本: {version_id}")
                if domain not in catalog.versions[version_id].domains:
                    raise ValueError(
                        f"模型版本 {version_id} 不适配数据域 {domain}"
                    )
        normalized.append(event)
    normalized.sort(
        key=lambda item: (
            item["time"],
            item["order"],
            0 if item["kind"] == "version_switch" else 1,
            item["event_id"],
        )
    )
    return normalized


def generate_scenario(
    seed: int,
    request_count: int = 36,
    time_horizon: int = 10,
    device_memory_bytes: int | None = None,
    shared_slot_capacity: int = 5,
    events: Iterable[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], Catalog, list[Request], list[dict[str, Any]]]:
    raw_catalog, catalog = generate_catalog(
        seed,
        device_memory_bytes=device_memory_bytes,
        shared_slot_capacity=shared_slot_capacity,
    )
    requests = generate_requests(seed, request_count, time_horizon)
    normalized_events = validate_events(events or [], catalog)
    peak_requests: list[Request] = []
    for event in normalized_events:
        if event["kind"] == "request_peak":
            peak_requests.extend(
                generate_peak_requests(
                    seed,
                    event["event_id"],
                    event["time"],
                    event["domain"],
                    event["count"],
                )
            )
    requests.extend(peak_requests)
    request_ids = [request.request_id for request in requests]
    if len(request_ids) != len(set(request_ids)):
        raise ValueError("请求标识重复")
    requests.sort(
        key=lambda request: (
            request.arrival_time,
            -request.deadline_level,
            request.request_id,
        )
    )
    return raw_catalog, catalog, requests, normalized_events
