"""Tolerant extraction and canonical normalization of the engineering model.

Validation uses the low-level extractors in this module so that it can report a
field path for every rejection.  The engine only consumes :class:`NormalizedProject`,
which is created after validation has succeeded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .util import (
    as_number,
    clone,
    first_value,
    fingerprint,
    is_number,
    round6,
)


DEVICE_TYPE_ALIASES = {
    "smart_meter": "smart_meter",
    "smartmeter": "smart_meter",
    "electricity_meter": "smart_meter",
    "meter": "smart_meter",
    "电能表": "smart_meter",
    "智能电表": "smart_meter",
    "metering_terminal": "metering_terminal",
    "meter_terminal": "metering_terminal",
    "terminal": "metering_terminal",
    "计量终端": "metering_terminal",
}

FLOW_TYPE_ALIASES = {
    "metering_uplink": "metering_uplink",
    "metering_data": "metering_uplink",
    "measurement_upload": "metering_uplink",
    "data_upload": "metering_uplink",
    "计量数据上送": "metering_uplink",
    "control_command": "control_command",
    "remote_control": "control_command",
    "control": "control_command",
    "遥控指令": "control_command",
    "firmware_upgrade": "firmware_upgrade",
    "firmware": "firmware_upgrade",
    "upgrade": "firmware_upgrade",
    "固件升级": "firmware_upgrade",
}

EVENT_TYPE_ALIASES = {
    "fault": "fault",
    "link_fault": "fault",
    "failure": "fault",
    "down": "fault",
    "故障": "fault",
    "recovery": "recovery",
    "link_recovery": "recovery",
    "restore": "recovery",
    "recover": "recovery",
    "恢复": "recovery",
}

PRIORITY_ALIASES = {
    "high": 1,
    "critical": 1,
    "urgent": 1,
    "高": 1,
    "medium": 2,
    "mid": 2,
    "normal": 2,
    "中": 2,
    "low": 3,
    "best_effort": 3,
    "低": 3,
}

THRESHOLD_ALIASES = {
    "max_latency_ms": ("max_latency_ms", "latency_ms", "max_latency", "latency_limit_ms"),
    "max_loss_pct": (
        "max_loss_pct",
        "loss_pct",
        "max_packet_loss_pct",
        "packet_loss_pct",
        "max_loss",
    ),
    "min_bandwidth_mbps": (
        "min_bandwidth_mbps",
        "bandwidth_mbps",
        "min_bandwidth",
        "min_available_bandwidth_mbps",
    ),
    "degraded_latency_ms": (
        "degraded_latency_ms",
        "degraded_max_latency_ms",
        "degraded_latency",
    ),
    "degraded_loss_pct": (
        "degraded_loss_pct",
        "degraded_max_loss_pct",
        "degraded_loss",
    ),
    "degraded_min_bandwidth_mbps": (
        "degraded_min_bandwidth_mbps",
        "degraded_min_bandwidth",
        "degraded_bandwidth_mbps",
    ),
}

SAMPLE_ALIASES = {
    "time": ("time", "logical_time", "t", "sample_time"),
    "latency_ms": ("latency_ms", "latency", "delay_ms", "rtt_ms"),
    "loss_pct": ("loss_pct", "packet_loss_pct", "loss", "packet_loss"),
    "available_bandwidth_mbps": (
        "available_bandwidth_mbps",
        "bandwidth_mbps",
        "available_bandwidth",
        "bandwidth",
        "capacity_mbps",
    ),
}


def records_from(value: Any, id_keys: tuple[str, ...] = ("id",)) -> list[dict[str, Any]]:
    """Normalize a list or an id-keyed mapping into a list of records."""
    if value is None:
        return []
    if isinstance(value, dict):
        result = []
        for key, item in value.items():
            if isinstance(item, dict):
                record = clone(item)
                if not any(record.get(id_key) is not None for id_key in id_keys):
                    record["id"] = key
                result.append(record)
            else:
                result.append({"id": key, "value": clone(item)})
        return result
    if isinstance(value, (list, tuple)):
        result = []
        for item in value:
            if isinstance(item, dict):
                result.append(clone(item))
            elif isinstance(item, str):
                result.append({"id": item})
            else:
                result.append({"id": None, "value": clone(item)})
        return result
    return [{"id": None, "value": clone(value)}]


def nested_station_devices(station: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    seen = set()
    for key in ("devices", "meters", "terminals"):
        for record in records_from(station.get(key), ("id", "device_id")):
            identifier = record_id(record, "id", "device_id")
            if identifier is not None and str(identifier) in seen:
                continue
            if identifier is not None:
                seen.add(str(identifier))
            result.append(record)
    return result


def record_id(record: dict[str, Any], *keys: str) -> Any:
    return first_value(record, *(keys or ("id", "station_id", "path_id", "flow_id", "event_id")))


def normalized_device_type(value: Any) -> str | None:
    if value is None:
        return None
    return DEVICE_TYPE_ALIASES.get(str(value).strip().lower()) or DEVICE_TYPE_ALIASES.get(
        str(value).strip()
    )


def normalized_flow_type(value: Any) -> str | None:
    if value is None:
        return None
    return FLOW_TYPE_ALIASES.get(str(value).strip().lower()) or FLOW_TYPE_ALIASES.get(
        str(value).strip()
    )


def normalized_event_type(value: Any) -> str | None:
    if value is None:
        return None
    return EVENT_TYPE_ALIASES.get(str(value).strip().lower()) or EVENT_TYPE_ALIASES.get(
        str(value).strip()
    )


def normalized_priority(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if 1 <= value <= 9 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and 1 <= int(value) <= 9 else None
    text = str(value).strip()
    if text.isdigit():
        parsed = int(text)
        return parsed if 1 <= parsed <= 9 else None
    return PRIORITY_ALIASES.get(text.lower()) or PRIORITY_ALIASES.get(text)


def path_source_station(path: dict[str, Any]) -> Any:
    endpoints = path.get("endpoints")
    if isinstance(endpoints, dict):
        source = first_value(endpoints, "source_station_id", "source", "from", "src")
        if isinstance(source, dict):
            source = source.get("station_id") or source.get("id")
    elif isinstance(endpoints, list) and endpoints:
        source = endpoints[0]
        if isinstance(source, dict):
            source = source.get("station_id") or source.get("id")
    else:
        source = None
    return first_value(
        path,
        "source_station_id",
        "from_station_id",
        "src_station_id",
        "source",
        default=source,
    )


def path_destination_station(path: dict[str, Any]) -> Any:
    endpoints = path.get("endpoints")
    if isinstance(endpoints, dict):
        destination = first_value(
            endpoints, "destination_station_id", "destination", "to", "dst"
        )
        if isinstance(destination, dict):
            destination = destination.get("station_id") or destination.get("id")
    elif isinstance(endpoints, list) and endpoints:
        destination = endpoints[-1]
        if isinstance(destination, dict):
            destination = destination.get("station_id") or destination.get("id")
    else:
        destination = None
    return first_value(
        path,
        "destination_station_id",
        "to_station_id",
        "dst_station_id",
        "destination",
        default=destination,
    )


def path_operator(path: dict[str, Any]) -> Any:
    operator = first_value(
        path,
        "operator_id",
        "operator",
        "carrier",
        "carrier_id",
        "provider",
    )
    if isinstance(operator, dict):
        operator = operator.get("id") or operator.get("operator_id") or operator.get("code")
    return operator


def path_first_hop(path: dict[str, Any]) -> Any:
    first_hop = first_value(path, "first_hop", "first_hop_id", "first_hop_node")
    if isinstance(first_hop, dict):
        first_hop = first_hop.get("id") or first_hop.get("node_id") or first_hop.get("name")
    if first_hop is None:
        hops = path.get("hops")
        if isinstance(hops, list) and hops:
            hop = hops[0]
            first_hop = hop.get("id") or hop.get("node_id") if isinstance(hop, dict) else hop
    return first_hop


def path_capacity(path: dict[str, Any]) -> float | None:
    value = first_value(
        path,
        "capacity_mbps",
        "nominal_bandwidth_mbps",
        "bandwidth_capacity_mbps",
    )
    return as_number(value)


def default_health_thresholds(project: dict[str, Any]) -> dict[str, Any]:
    policy = project.get("policy") if isinstance(project.get("policy"), dict) else {}
    for container in (
        policy,
        project,
    ):
        value = first_value(
            container,
            "default_health_thresholds",
            "health_thresholds",
            "path_health_thresholds",
        )
        if isinstance(value, dict):
            return clone(value)
    return {}


def raw_path_thresholds(path: dict[str, Any]) -> dict[str, Any]:
    value = first_value(path, "health_thresholds", "thresholds", "health")
    return clone(value) if isinstance(value, dict) else {}


def merge_thresholds(defaults: dict[str, Any], path_values: dict[str, Any]) -> dict[str, Any]:
    merged = clone(defaults)
    merged.update(clone(path_values))
    return merged


def normalize_threshold_values(raw: dict[str, Any]) -> dict[str, float | None]:
    normalized: dict[str, float | None] = {}
    for key, aliases in THRESHOLD_ALIASES.items():
        value = first_value(raw, *aliases)
        normalized[key] = as_number(value)
    return normalized


def complete_thresholds(raw: dict[str, Any]) -> tuple[dict[str, float] | None, list[str]]:
    """Validate required availability thresholds and derive degraded limits."""
    values = normalize_threshold_values(raw)
    missing = [
        key
        for key in ("max_latency_ms", "max_loss_pct", "min_bandwidth_mbps")
        if values.get(key) is None
    ]
    invalid = []
    if values.get("max_latency_ms") is not None and values["max_latency_ms"] <= 0:
        invalid.append("max_latency_ms")
    if values.get("max_loss_pct") is not None and values["max_loss_pct"] < 0:
        invalid.append("max_loss_pct")
    if values.get("min_bandwidth_mbps") is not None and values["min_bandwidth_mbps"] < 0:
        invalid.append("min_bandwidth_mbps")
    if missing:
        return None, missing + invalid

    max_latency = float(values["max_latency_ms"])
    max_loss = float(values["max_loss_pct"])
    min_bandwidth = float(values["min_bandwidth_mbps"])
    degraded_latency = values.get("degraded_latency_ms")
    degraded_loss = values.get("degraded_loss_pct")
    degraded_bandwidth = values.get("degraded_min_bandwidth_mbps")
    if degraded_latency is None:
        degraded_latency = max_latency * 1.5
    if degraded_loss is None:
        degraded_loss = max_loss * 2.0
    if degraded_bandwidth is None:
        degraded_bandwidth = min_bandwidth * 0.5
    if degraded_latency < max_latency:
        invalid.append("degraded_latency_ms")
    if degraded_loss < max_loss:
        invalid.append("degraded_loss_pct")
    if degraded_bandwidth > min_bandwidth:
        invalid.append("degraded_min_bandwidth_mbps")
    if invalid:
        return None, sorted(set(invalid))
    return {
        "max_latency_ms": max_latency,
        "max_loss_pct": max_loss,
        "min_bandwidth_mbps": min_bandwidth,
        "degraded_latency_ms": float(degraded_latency),
        "degraded_loss_pct": float(degraded_loss),
        "degraded_min_bandwidth_mbps": float(degraded_bandwidth),
    }, []


def sample_value(sample: dict[str, Any], kind: str) -> Any:
    return first_value(sample, *SAMPLE_ALIASES[kind])


def sample_record(sample: dict[str, Any], original_index: int) -> dict[str, Any]:
    time_value = sample_value(sample, "time")
    latency = sample_value(sample, "latency_ms")
    loss = sample_value(sample, "loss_pct")
    bandwidth = sample_value(sample, "available_bandwidth_mbps")
    sample_id = first_value(sample, "sample_id", "probe_id", "id")
    return {
        "id": sample_id,
        "time": time_value,
        "latency_ms": latency,
        "loss_pct": loss,
        "available_bandwidth_mbps": bandwidth,
        "raw": clone(sample),
        "_order": original_index,
    }


def path_samples(path: dict[str, Any]) -> list[dict[str, Any]]:
    records = first_value(path, "samples", "probes", "telemetry", "measurements")
    if records is None:
        return []
    return [sample_record(item, index) for index, item in enumerate(records) if isinstance(item, dict)]


def flow_five_tuple(flow: dict[str, Any]) -> dict[str, Any]:
    value = flow.get("five_tuple") if isinstance(flow.get("five_tuple"), dict) else {}
    source = value.get("source") if isinstance(value.get("source"), dict) else {}
    destination = value.get("destination") if isinstance(value.get("destination"), dict) else {}
    return {
        "source_station_id": first_value(
            flow,
            "source_station_id",
            "src_station_id",
            "from_station_id",
            default=first_value(
                value, "source_station_id", "src_station_id", default=source.get("station_id")
            ),
        ),
        "source_device_id": first_value(
            flow,
            "source_device_id",
            "src_device_id",
            default=first_value(
                value,
                "source_device_id",
                "src_device_id",
                default=source.get("device_id"),
            ),
        ),
        "destination_station_id": first_value(
            flow,
            "destination_station_id",
            "dst_station_id",
            "to_station_id",
            default=first_value(
                value,
                "destination_station_id",
                "dst_station_id",
                default=destination.get("station_id"),
            ),
        ),
        "destination_device_id": first_value(
            flow,
            "destination_device_id",
            "dst_device_id",
            default=first_value(
                value,
                "destination_device_id",
                "dst_device_id",
                default=destination.get("device_id"),
            ),
        ),
        "service": first_value(
            flow,
            "service",
            "protocol",
            "service_type",
            default=first_value(value, "service", "protocol"),
        ),
    }


def flow_priority(flow: dict[str, Any]) -> int | None:
    return normalized_priority(first_value(flow, "priority", "priority_level", "rank"))


def flow_type(flow: dict[str, Any]) -> str | None:
    value = first_value(flow, "flow_type", "business_type", "service_type")
    if value is None:
        value = flow_five_tuple(flow).get("service")
    return normalized_flow_type(value)


def flow_candidate_path_ids(flow: dict[str, Any]) -> list[Any]:
    values = first_value(
        flow,
        "candidate_path_ids",
        "candidate_paths",
        "path_ids",
        "paths",
    )
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        values = [values]
    result = []
    for value in values:
        if isinstance(value, dict):
            value = value.get("path_id") or value.get("id")
        result.append(value)
    return result


def flow_bandwidth(flow: dict[str, Any]) -> float | None:
    return as_number(
        first_value(
            flow,
            "bandwidth_mbps",
            "bandwidth_requirement_mbps",
            "required_bandwidth_mbps",
            "demand_mbps",
            "bandwidth",
        )
    )


def flow_max_latency(flow: dict[str, Any]) -> float | None:
    return as_number(
        first_value(
            flow,
            "max_latency_ms",
            "latency_limit_ms",
            "max_latency",
            "latency_constraint_ms",
        )
    )


def flow_time(flow: dict[str, Any], kind: str) -> float | None:
    if kind == "start":
        value = first_value(flow, "start_time", "arrival_time", "active_from")
    else:
        value = first_value(flow, "end_time", "active_to", "departure_time")
    return as_number(value)


def event_type(event: dict[str, Any]) -> str | None:
    return normalized_event_type(first_value(event, "type", "event_type", "kind"))


def event_path_id(event: dict[str, Any]) -> Any:
    value = first_value(event, "path_id", "link_id", "target_path_id")
    if isinstance(value, dict):
        value = value.get("path_id") or value.get("id")
    return value


def event_time(event: dict[str, Any]) -> float | None:
    return as_number(first_value(event, "time", "logical_time", "t"))


def _normalized_weight_map(policy: dict[str, Any]) -> dict[str, float]:
    raw = policy.get("score_weights") or policy.get("weights") or {}
    if not isinstance(raw, dict):
        raw = {}
    aliases = {
        "latency": ("latency", "delay", "latency_weight"),
        "loss": ("loss", "packet_loss", "loss_weight"),
        "bandwidth": ("bandwidth", "bw", "bandwidth_weight"),
    }
    values = {}
    for key, names in aliases.items():
        value = as_number(first_value(raw, *names))
        values[key] = value if value is not None and value >= 0 else None
    if any(value is None for value in values.values()):
        values = {"latency": 0.45, "loss": 0.35, "bandwidth": 0.20}
    total = sum(values.values())
    if total <= 0:
        values = {"latency": 0.45, "loss": 0.35, "bandwidth": 0.20}
        total = 1.0
    return {key: round6(value / total) for key, value in values.items()}


def _normalize_backup_rule(policy: dict[str, Any]) -> dict[str, Any]:
    raw = policy.get("backup_rule")
    if raw is None:
        raw = policy.get("backup_rules")
    if isinstance(raw, str):
        mode_text = raw.strip().lower()
        if mode_text in {"any", "none", "shared", "allow_shared_first_hop"}:
            mode = "any"
        elif mode_text in {"prefer", "prefer_first_hop_disjoint"}:
            mode = "prefer"
        else:
            mode = "strict"
    elif isinstance(raw, dict):
        mode_text = str(raw.get("mode", "strict")).strip().lower()
        if raw.get("require_first_hop_disjoint") is False:
            mode = "prefer"
        elif mode_text in {"any", "none", "shared", "allow_shared_first_hop"}:
            mode = "any"
        elif mode_text in {"prefer", "prefer_first_hop_disjoint"}:
            mode = "prefer"
        else:
            mode = "strict"
    else:
        mode = "strict"
    return {
        "mode": mode,
        "require_first_hop_disjoint": mode == "strict",
    }


def normalized_policy(project: dict[str, Any]) -> dict[str, Any]:
    raw = project.get("policy") if isinstance(project.get("policy"), dict) else {}
    stability_window = as_number(
        first_value(raw, "stability_window", "flap_window", default=4)
    )
    if stability_window is None or stability_window <= 0:
        stability_window = 4.0
    flap_threshold_raw = first_value(raw, "flap_switch_threshold", default=2)
    flap_threshold = int(flap_threshold_raw) if is_number(flap_threshold_raw) else 2
    flap_threshold = max(2, flap_threshold)
    failback_ticks_raw = first_value(raw, "failback_stable_ticks", default=1)
    failback_ticks = int(failback_ticks_raw) if is_number(failback_ticks_raw) else 1
    failback_ticks = max(1, failback_ticks)
    balance_weight = as_number(first_value(raw, "balance_weight", default=0.05))
    if balance_weight is None or balance_weight < 0:
        balance_weight = 0.05
    sla_tick_seconds = as_number(
        first_value(raw, "sla_tick_seconds", "logical_tick_seconds", default=1.0)
    )
    if sla_tick_seconds is None or sla_tick_seconds <= 0:
        sla_tick_seconds = 1.0
    failback_enabled = first_value(raw, "failback_enabled", default=True)
    return {
        "source": clone(raw),
        "score_weights": _normalized_weight_map(raw),
        "backup_rule": _normalize_backup_rule(raw),
        "stability_window": round6(stability_window),
        "flap_switch_threshold": flap_threshold,
        "failback_enabled": bool(failback_enabled),
        "failback_stable_ticks": failback_ticks,
        "balance_weight": round6(balance_weight),
        "sla_tick_seconds": round6(sla_tick_seconds),
        "aggregation": {
            "latency_ms": "arithmetic_mean",
            "loss_pct": "arithmetic_mean",
            "available_bandwidth_mbps": "minimum",
            "same_time_order": "sample_id_then_metrics_then_input_index",
        },
    }


@dataclass
class PathModel:
    id: str
    source_station_id: str
    destination_station_id: str
    operator_id: str
    first_hop: str
    capacity_mbps: float | None
    access_type: str | None
    thresholds: dict[str, float]
    samples: list[dict[str, Any]]
    raw: dict[str, Any]
    index: int


@dataclass
class FlowModel:
    id: str
    priority: int
    flow_type: str
    bandwidth_mbps: float
    max_latency_ms: float
    start_time: float
    end_time: float
    candidate_path_ids: list[str]
    five_tuple: dict[str, Any]
    supply_office_id: str | None
    raw: dict[str, Any]
    index: int


@dataclass
class EventModel:
    id: str
    time: float
    kind: str
    path_id: str
    reason: str
    raw: dict[str, Any]
    index: int


@dataclass
class NormalizedProject:
    raw: dict[str, Any]
    version: str
    offices: dict[str, dict[str, Any]]
    stations: dict[str, dict[str, Any]]
    devices: dict[str, dict[str, Any]]
    operators: dict[str, dict[str, Any]]
    paths: dict[str, PathModel]
    flows: dict[str, FlowModel]
    events: list[EventModel]
    times: list[float | int]
    policy: dict[str, Any]
    project_fingerprint: str
    default_thresholds: dict[str, Any] = field(default_factory=dict)

    def path_list(self) -> list[PathModel]:
        return [self.paths[key] for key in sorted(self.paths)]

    def flow_list(self) -> list[FlowModel]:
        return [self.flows[key] for key in sorted(self.flows)]

    def flow_order(self) -> list[FlowModel]:
        return sorted(self.flows.values(), key=lambda flow: (flow.priority, flow.id))


def _times_from_project(project: dict[str, Any], paths: Iterable[PathModel], flows: Iterable[FlowModel], events: Iterable[EventModel]) -> list[float | int]:
    simulation = project.get("simulation") if isinstance(project.get("simulation"), dict) else {}
    raw_times = first_value(
        simulation,
        "times",
        "logical_times",
        "time_points",
        default=first_value(project, "times", "logical_times"),
    )
    times = []
    if isinstance(raw_times, (list, tuple)):
        for value in raw_times:
            number = as_number(value)
            if number is not None:
                times.append(number)
    if times:
        return [round6(value) for value in sorted(set(times))]

    candidates: list[float] = []
    for path in paths:
        candidates.extend(float(sample["time"]) for sample in path.samples)
    for flow in flows:
        candidates.append(flow.start_time)
        candidates.append(flow.end_time)
    for event in events:
        candidates.append(event.time)
    if not candidates:
        return [0]
    minimum = min(candidates)
    maximum = max(candidates)
    if (
        all(float(value).is_integer() for value in candidates)
        and maximum - minimum <= 2000
    ):
        return [int(value) for value in range(int(minimum), int(maximum) + 1)]
    return [round6(value) for value in sorted(set(candidates))]


def normalize_project(project: dict[str, Any]) -> NormalizedProject:
    raw = clone(project)
    version = str(first_value(project, "schema_version", "version", default="1.0"))

    office_records = records_from(project.get("supply_offices"), ("id", "office_id"))
    offices: dict[str, dict[str, Any]] = {}
    for index, record in enumerate(office_records):
        office_id = record_id(record, "id", "office_id", "supply_office_id")
        if office_id is not None:
            record["id"] = str(office_id)
            record["_index"] = index
            offices[str(office_id)] = record

    operator_records = records_from(project.get("operators"), ("id", "operator_id", "code"))
    operators: dict[str, dict[str, Any]] = {}
    for index, record in enumerate(operator_records):
        operator_id = record_id(record, "id", "operator_id", "code")
        if operator_id is not None:
            record["id"] = str(operator_id)
            record["_index"] = index
            operators[str(operator_id)] = record

    station_records = records_from(project.get("stations"), ("id", "station_id"))
    stations: dict[str, dict[str, Any]] = {}
    devices: dict[str, dict[str, Any]] = {}
    for index, record in enumerate(station_records):
        station_id = record_id(record, "id", "station_id")
        if station_id is None:
            continue
        station_id = str(station_id)
        record["id"] = station_id
        record["_index"] = index
        station_devices = nested_station_devices(record)
        for device_index, device in enumerate(station_devices):
            device_id = record_id(device, "id", "device_id")
            if device_id is None:
                continue
            device_id = str(device_id)
            device["id"] = device_id
            device["station_id"] = station_id
            device["_index"] = device_index
            device["device_type"] = normalized_device_type(
                first_value(device, "device_type", "type", "kind")
            )
            devices[device_id] = device
        stations[station_id] = record

    for device_index, device in enumerate(
        records_from(project.get("devices"), ("id", "device_id"))
    ):
        device_id = record_id(device, "id", "device_id")
        if device_id is None:
            continue
        device_id = str(device_id)
        device["id"] = device_id
        device["station_id"] = first_value(device, "station_id", "belongs_to_station_id")
        device["_index"] = device_index
        device["device_type"] = normalized_device_type(
            first_value(device, "device_type", "type", "kind")
        )
        devices[device_id] = device

    default_thresholds = merge_thresholds(
        default_health_thresholds(project),
        {},
    )
    paths: dict[str, PathModel] = {}
    path_records = records_from(project.get("paths") or project.get("candidate_paths"), ("id", "path_id"))
    for index, record in enumerate(path_records):
        path_id = record_id(record, "id", "path_id")
        if path_id is None:
            continue
        path_id = str(path_id)
        thresholds, _ = complete_thresholds(
            merge_thresholds(default_thresholds, raw_path_thresholds(record))
        )
        assert thresholds is not None
        capacity = path_capacity(record)
        paths[path_id] = PathModel(
            id=path_id,
            source_station_id=str(path_source_station(record)),
            destination_station_id=str(path_destination_station(record)),
            operator_id=str(path_operator(record)),
            first_hop=str(path_first_hop(record)),
            capacity_mbps=capacity,
            access_type=first_value(record, "access_type", "link_type", "bearing_type"),
            thresholds=thresholds,
            samples=path_samples(record),
            raw=record,
            index=index,
        )

    flow_records = records_from(project.get("business_flows") or project.get("flows"), ("id", "flow_id"))
    policy = normalized_policy(project)
    flows_stage: list[tuple[dict[str, Any], int]] = []
    for index, record in enumerate(flow_records):
        flow_id = record_id(record, "id", "flow_id")
        if flow_id is not None:
            flows_stage.append((record, index))

    preliminary: list[FlowModel] = []
    for record, index in flows_stage:
        flow_id = str(record_id(record, "id", "flow_id"))
        priority = flow_priority(record) or 9
        five = flow_five_tuple(record)
        source_station = five.get("source_station_id")
        station = stations.get(str(source_station)) if source_station is not None else None
        supply_office = first_value(station or {}, "supply_office_id", "office_id")
        start_time = flow_time(record, "start")
        end_time = flow_time(record, "end")
        preliminary.append(
            FlowModel(
                id=flow_id,
                priority=priority,
                flow_type=flow_type(record) or "metering_uplink",
                bandwidth_mbps=flow_bandwidth(record) or 0.0,
                max_latency_ms=flow_max_latency(record) or 0.0,
                start_time=0.0 if start_time is None else start_time,
                end_time=0.0 if end_time is None else end_time,
                candidate_path_ids=[str(value) for value in flow_candidate_path_ids(record)],
                five_tuple=five,
                supply_office_id=str(supply_office) if supply_office is not None else None,
                raw=record,
                index=index,
            )
        )

    event_records = records_from(project.get("events") or project.get("link_events"), ("id", "event_id"))
    events: list[EventModel] = []
    for index, record in enumerate(event_records):
        event_id = record_id(record, "id", "event_id")
        events.append(
            EventModel(
                id=str(event_id if event_id is not None else f"EV-{index + 1:03d}"),
                time=event_time(record) or 0.0,
                kind=event_type(record) or "fault",
                path_id=str(event_path_id(record)),
                reason=str(first_value(record, "reason", "description", default="")),
                raw=record,
                index=index,
            )
        )

    times = _times_from_project(project, paths.values(), preliminary, events)
    max_time = float(max(times)) if times else 0.0
    flows: dict[str, FlowModel] = {}
    for flow in preliminary:
        if flow_time(flow.raw, "end") is None:
            flow.end_time = max_time
        flows[flow.id] = flow

    return NormalizedProject(
        raw=raw,
        version=version,
        offices=offices,
        stations=stations,
        devices=devices,
        operators=operators,
        paths=paths,
        flows=flows,
        events=sorted(events, key=lambda event: (event.time, event.id, event.index)),
        times=times,
        policy=policy,
        project_fingerprint=fingerprint(project),
        default_thresholds=default_thresholds,
    )
