"""Strict JSON loader and normalization for projects and device ledgers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .errors import BusinessError, validation_error
from .models import Device, DeviceLedger, Project, Rack, Request, Service, Shard
from .util import (
    is_int,
    is_number,
    read_json,
    require_nonempty_str,
    require_positive_int,
    require_positive_number,
)

DEFAULT_RACK_BANDWIDTH = 1_000_000_000
DEFAULT_DEVICE_BANDWIDTH = 2_500_000_000


def _as_list(payload: Any, *, label: str, code: str) -> list[Any]:
    if not isinstance(payload, list):
        raise validation_error(code, f"{label} must be a JSON array", path=label)
    return payload


def _optional_list(value: Any, *, label: str, code: str) -> list[Any]:
    if value is None:
        return []
    return _as_list(value, label=label, code=code)


def _validate_shape(value: Any, *, shard_id: str, field: str) -> tuple[int, ...]:
    if not isinstance(value, list):
        raise validation_error(
            "SHARD_TENSOR_SHAPE_INVALID",
            f"{field} must be an array of positive integer dimensions",
            shard_id=shard_id,
            path=f"shards.{shard_id}.{field}",
            details={"value": value},
        )
    dimensions: list[int] = []
    for index, dimension in enumerate(value):
        if not is_int(dimension) or dimension <= 0:
            raise validation_error(
                "SHARD_TENSOR_SHAPE_INVALID",
                f"{field}[{index}] must be a positive integer",
                shard_id=shard_id,
                path=f"shards.{shard_id}.{field}",
                details={"index": index, "value": dimension},
            )
        dimensions.append(int(dimension))
    return tuple(dimensions)


def _parse_request(raw: Any, index: int) -> Request:
    if not isinstance(raw, dict):
        raise validation_error(
            "REQUEST_INVALID",
            f"requests[{index}] must be an object",
            path=f"requests[{index}]",
        )
    request_id = require_nonempty_str(
        raw.get("request_id"),
        code="REQUEST_ID_INVALID",
        message=f"requests[{index}].request_id must be a non-empty string",
        path=f"requests[{index}].request_id",
    )
    service_ids_raw = raw.get("service_ids", [])
    if not isinstance(service_ids_raw, list):
        raise validation_error(
            "REQUEST_SERVICE_IDS_INVALID",
            f"request {request_id} service_ids must be an array",
            path=f"requests.{request_id}.service_ids",
        )
    service_ids: list[str] = []
    for item in service_ids_raw:
        if not isinstance(item, str) or not item.strip():
            raise validation_error(
                "REQUEST_SERVICE_IDS_INVALID",
                f"request {request_id} contains an invalid service id",
                path=f"requests.{request_id}.service_ids",
                details={"value": item},
            )
        service_ids.append(item.strip())
    if len(service_ids) != len(set(service_ids)):
        raise validation_error(
            "REQUEST_SERVICE_IDS_INVALID",
            f"request {request_id} has duplicate service ids",
            path=f"requests.{request_id}.service_ids",
        )
    deadline_ms = require_positive_number(
        raw.get("deadline_ms"),
        code="REQUEST_DEADLINE_INVALID",
        message=f"request {request_id}.deadline_ms must be a positive number",
        path=f"requests.{request_id}.deadline_ms",
    )
    arrival_ms_raw = raw.get("arrival_ms", 0.0)
    if not is_number(arrival_ms_raw) or float(arrival_ms_raw) < 0:
        raise validation_error(
            "REQUEST_ARRIVAL_INVALID",
            f"request {request_id}.arrival_ms must be a non-negative number",
            path=f"requests.{request_id}.arrival_ms",
        )
    return Request(
        request_id=request_id,
        service_ids=tuple(service_ids),
        deadline_ms=deadline_ms,
        arrival_ms=float(arrival_ms_raw),
    )


def _parse_service(raw: Any, index: int) -> Service:
    if not isinstance(raw, dict):
        raise validation_error(
            "SERVICE_INVALID",
            f"services[{index}] must be an object",
            path=f"services[{index}]",
        )
    service_id = require_nonempty_str(
        raw.get("service_id"),
        code="SERVICE_ID_INVALID",
        message=f"services[{index}].service_id must be a non-empty string",
        path=f"services[{index}].service_id",
    )
    request_id = require_nonempty_str(
        raw.get("request_id"),
        code="SERVICE_REQUEST_INVALID",
        message=f"service {service_id}.request_id must be a non-empty string",
        path=f"services.{service_id}.request_id",
    )
    display_name_raw = raw.get("display_name", service_id)
    display_name = (
        display_name_raw.strip()
        if isinstance(display_name_raw, str) and display_name_raw.strip()
        else service_id
    )
    rack_affinity_raw = raw.get("rack_affinity")
    if rack_affinity_raw is not None and (
        not isinstance(rack_affinity_raw, str) or not rack_affinity_raw.strip()
    ):
        raise validation_error(
            "SERVICE_RACK_AFFINITY_INVALID",
            f"service {service_id}.rack_affinity must be a non-empty string or null",
            path=f"services.{service_id}.rack_affinity",
        )
    return Service(
        service_id=service_id,
        request_id=request_id,
        display_name=display_name,
        rack_affinity=rack_affinity_raw.strip() if rack_affinity_raw else None,
    )


def _compatible_types(raw: dict[str, Any], shard_id: str) -> tuple[str, ...]:
    candidate: Any = None
    for key in ("compatible_device_types", "device_types", "required_device_types"):
        if key in raw:
            candidate = raw[key]
            break
    if candidate is None and "device_type" in raw:
        candidate = [raw["device_type"]]
    if not isinstance(candidate, list) or not candidate:
        raise validation_error(
            "SHARD_DEVICE_TYPES_INVALID",
            "compatible_device_types must be a non-empty string array",
            shard_id=shard_id,
            path=f"shards.{shard_id}.compatible_device_types",
            details={"value": candidate},
        )
    result: list[str] = []
    for item in candidate:
        if not isinstance(item, str) or not item.strip():
            raise validation_error(
                "SHARD_DEVICE_TYPES_INVALID",
                "compatible_device_types contains a non-string or empty value",
                shard_id=shard_id,
                path=f"shards.{shard_id}.compatible_device_types",
                details={"value": item},
            )
        result.append(item.strip())
    if len(result) != len(set(result)):
        raise validation_error(
            "SHARD_DEVICE_TYPES_INVALID",
            "compatible_device_types contains duplicates",
            shard_id=shard_id,
            path=f"shards.{shard_id}.compatible_device_types",
        )
    return tuple(result)


def _parse_shard(raw: Any, index: int) -> Shard:
    if not isinstance(raw, dict):
        raise validation_error(
            "SHARD_INVALID",
            f"shards[{index}] must be an object",
            path=f"shards[{index}]",
        )
    shard_id_raw = raw.get("shard_id")
    if not isinstance(shard_id_raw, str) or not shard_id_raw.strip():
        raise validation_error(
            "SHARD_ID_INVALID",
            f"shards[{index}].shard_id must be a non-empty string",
            shard_id=f"<shards[{index}]>",
            path=f"shards[{index}].shard_id",
            details={"value": shard_id_raw},
        )
    shard_id = shard_id_raw.strip()
    service_id = require_nonempty_str(
        raw.get("service_id"),
        code="SHARD_SERVICE_INVALID",
        message=f"shard {shard_id}.service_id must be a non-empty string",
        shard_id=shard_id,
        path=f"shards.{shard_id}.service_id",
    )
    predecessors_raw = raw.get("predecessors", [])
    if not isinstance(predecessors_raw, list):
        raise validation_error(
            "SHARD_PREDECESSORS_INVALID",
            f"shard {shard_id}.predecessors must be an array",
            shard_id=shard_id,
            path=f"shards.{shard_id}.predecessors",
        )
    predecessors: list[str] = []
    for item in predecessors_raw:
        if not isinstance(item, str) or not item.strip():
            raise validation_error(
                "SHARD_PREDECESSORS_INVALID",
                f"shard {shard_id}.predecessors contains an invalid shard id",
                shard_id=shard_id,
                path=f"shards.{shard_id}.predecessors",
                details={"value": item},
            )
        predecessors.append(item.strip())
    if len(predecessors) != len(set(predecessors)):
        raise validation_error(
            "SHARD_PREDECESSORS_INVALID",
            f"shard {shard_id}.predecessors contains duplicates",
            shard_id=shard_id,
            path=f"shards.{shard_id}.predecessors",
        )
    if shard_id in predecessors:
        raise validation_error(
            "GRAPH_SELF_DEPENDENCY",
            f"shard {shard_id} depends on itself",
            shard_id=shard_id,
            path=f"shards.{shard_id}.predecessors",
        )
    param_bytes = require_positive_int(
        raw.get("param_bytes"),
        code="SHARD_PARAM_BYTES_INVALID",
        message=f"shard {shard_id}.param_bytes must be a positive integer",
        shard_id=shard_id,
        path=f"shards.{shard_id}.param_bytes",
    )
    compute_value = require_positive_number(
        raw.get("compute"),
        code="SHARD_COMPUTE_INVALID",
        message=f"shard {shard_id}.compute must be a positive finite number",
        shard_id=shard_id,
        path=f"shards.{shard_id}.compute",
    )
    input_shape = _validate_shape(
        raw.get("input_shape", []), shard_id=shard_id, field="input_shape"
    )
    output_shape = _validate_shape(
        raw.get("output_shape", []), shard_id=shard_id, field="output_shape"
    )
    dtype_bytes = raw.get("dtype_bytes", 4)
    if not is_int(dtype_bytes) or dtype_bytes <= 0:
        raise validation_error(
            "SHARD_DTYPE_BYTES_INVALID",
            f"shard {shard_id}.dtype_bytes must be a positive integer",
            shard_id=shard_id,
            path=f"shards.{shard_id}.dtype_bytes",
            details={"value": dtype_bytes},
        )
    return Shard(
        shard_id=shard_id,
        service_id=service_id,
        predecessors=tuple(predecessors),
        param_bytes=param_bytes,
        compute=compute_value,
        input_shape=input_shape,
        output_shape=output_shape,
        dtype_bytes=dtype_bytes,
        compatible_device_types=_compatible_types(raw, shard_id),
    )


def parse_project(payload: Any) -> Project:
    if not isinstance(payload, dict):
        raise validation_error(
            "PROJECT_INVALID", "project root must be a JSON object", path="project"
        )
    project_id = require_nonempty_str(
        payload.get("project_id"),
        code="PROJECT_ID_INVALID",
        message="project_id must be a non-empty string",
        path="project_id",
    )
    request_values = _as_list(
        payload.get("requests"), label="requests", code="REQUESTS_INVALID"
    )
    service_values = _as_list(
        payload.get("services"), label="services", code="SERVICES_INVALID"
    )
    shard_values = _as_list(payload.get("shards"), label="shards", code="SHARDS_INVALID")
    if not shard_values:
        raise validation_error(
            "SHARDS_EMPTY", "project must contain at least one shard", path="shards"
        )

    requests: list[Request] = []
    request_ids: set[str] = set()
    for index, raw in enumerate(request_values):
        request = _parse_request(raw, index)
        if request.request_id in request_ids:
            raise validation_error(
                "REQUEST_DUPLICATE",
                f"duplicate request id: {request.request_id}",
                path=f"requests.{request.request_id}",
            )
        request_ids.add(request.request_id)
        requests.append(request)

    services: list[Service] = []
    service_ids: set[str] = set()
    for index, raw in enumerate(service_values):
        service = _parse_service(raw, index)
        if service.service_id in service_ids:
            raise validation_error(
                "SERVICE_DUPLICATE",
                f"duplicate service id: {service.service_id}",
                path=f"services.{service.service_id}",
            )
        if service.request_id not in request_ids:
            raise validation_error(
                "SERVICE_REQUEST_UNKNOWN",
                f"service {service.service_id} references unknown request {service.request_id}",
                path=f"services.{service.service_id}.request_id",
                details={"request_id": service.request_id},
            )
        service_ids.add(service.service_id)
        services.append(service)

    # A request may omit service_ids. In that case, derive membership from
    # services.request_id; otherwise verify both directions are consistent.
    request_to_services: dict[str, list[str]] = {request_id: [] for request_id in request_ids}
    for service in services:
        request_to_services[service.request_id].append(service.service_id)
    normalized_requests: list[Request] = []
    for request in requests:
        if request.service_ids:
            unknown = [sid for sid in request.service_ids if sid not in service_ids]
            if unknown:
                raise validation_error(
                    "REQUEST_SERVICE_UNKNOWN",
                    f"request {request.request_id} references unknown services",
                    path=f"requests.{request.request_id}.service_ids",
                    details={"unknown_service_ids": unknown},
                )
            mismatch = [
                sid
                for sid in request.service_ids
                if next(s for s in services if s.service_id == sid).request_id != request.request_id
            ]
            if mismatch:
                raise validation_error(
                    "REQUEST_SERVICE_MISMATCH",
                    f"request {request.request_id} contains services assigned to another request",
                    path=f"requests.{request.request_id}.service_ids",
                    details={"mismatched_service_ids": mismatch},
                )
            normalized_requests.append(request)
        else:
            normalized_requests.append(
                Request(
                    request_id=request.request_id,
                    service_ids=tuple(sorted(request_to_services[request.request_id])),
                    deadline_ms=request.deadline_ms,
                    arrival_ms=request.arrival_ms,
                )
            )

    shards: list[Shard] = []
    shard_ids: set[str] = set()
    for index, raw in enumerate(shard_values):
        shard = _parse_shard(raw, index)
        if shard.shard_id in shard_ids:
            raise validation_error(
                "SHARD_DUPLICATE",
                f"duplicate shard id: {shard.shard_id}",
                shard_id=shard.shard_id,
                path=f"shards.{shard.shard_id}",
            )
        if shard.service_id not in service_ids:
            raise validation_error(
                "SHARD_SERVICE_UNKNOWN",
                f"shard {shard.shard_id} references unknown service {shard.service_id}",
                shard_id=shard.shard_id,
                path=f"shards.{shard.shard_id}.service_id",
                details={"service_id": shard.service_id},
            )
        shard_ids.add(shard.shard_id)
        shards.append(shard)

    return Project(
        project_id=project_id,
        requests=tuple(normalized_requests),
        services=tuple(services),
        shards=tuple(shards),
    )


def load_project(path: str | Path) -> Project:
    return parse_project(read_json(path, "project"))


def _rack_bandwidth(raw: dict[str, Any], rack_id: str) -> int:
    for key in (
        "inter_rack_bandwidth_bytes_per_second",
        "bandwidth_bytes_per_second",
        "inter_rack_bandwidth_bps",
    ):
        if key in raw:
            return require_positive_int(
                raw[key],
                code="RACK_BANDWIDTH_INVALID",
                message=f"rack {rack_id}.{key} must be a positive integer",
                path=f"racks.{rack_id}.{key}",
            )
    return DEFAULT_RACK_BANDWIDTH


def _parse_rack(raw: Any, index: int) -> Rack:
    if not isinstance(raw, dict):
        raise validation_error(
            "RACK_INVALID",
            f"racks[{index}] must be an object",
            path=f"racks[{index}]",
        )
    rack_id = require_nonempty_str(
        raw.get("rack_id"),
        code="RACK_ID_INVALID",
        message=f"racks[{index}].rack_id must be a non-empty string",
        path=f"racks[{index}].rack_id",
    )
    return Rack(
        rack_id=rack_id,
        inter_rack_bandwidth_bytes_per_second=_rack_bandwidth(raw, rack_id),
    )


def parse_device(raw: Any, *, index: int | None = None, allow_unknown_rack: bool = False) -> Device:
    label = f"devices[{index}]" if index is not None else "event.device"
    if not isinstance(raw, dict):
        raise validation_error("DEVICE_INVALID", f"{label} must be an object", path=label)
    device_id_raw = raw.get("device_id")
    if not isinstance(device_id_raw, str) or not device_id_raw.strip():
        raise validation_error(
            "DEVICE_ID_INVALID",
            f"{label}.device_id must be a non-empty string",
            path=f"{label}.device_id",
            details={"value": device_id_raw},
        )
    device_id = device_id_raw.strip()
    rack_id = require_nonempty_str(
        raw.get("rack_id"),
        code="DEVICE_RACK_INVALID",
        message=f"device {device_id}.rack_id must be a non-empty string",
        device_id=device_id,
        path=f"{label}.rack_id",
    )
    device_type = require_nonempty_str(
        raw.get("device_type"),
        code="DEVICE_TYPE_INVALID",
        message=f"device {device_id}.device_type must be a non-empty string",
        device_id=device_id,
        path=f"{label}.device_type",
    )
    memory_bytes = require_positive_int(
        raw.get("memory_bytes"),
        code="DEVICE_MEMORY_INVALID",
        message=f"device {device_id}.memory_bytes must be a positive integer",
        device_id=device_id,
        path=f"{label}.memory_bytes",
    )
    compute_weight = require_positive_number(
        raw.get("compute_weight"),
        code="DEVICE_COMPUTE_WEIGHT_INVALID",
        message=f"device {device_id}.compute_weight must be a positive number",
        device_id=device_id,
        path=f"{label}.compute_weight",
    )
    compute_capacity: float | None = None
    if raw.get("compute_capacity") is not None:
        compute_capacity = require_positive_number(
            raw.get("compute_capacity"),
            code="DEVICE_COMPUTE_CAPACITY_INVALID",
            message=f"device {device_id}.compute_capacity must be a positive number",
            device_id=device_id,
            path=f"{label}.compute_capacity",
        )
    bandwidth = raw.get(
        "bandwidth_bytes_per_second",
        raw.get("bandwidth_bps", DEFAULT_DEVICE_BANDWIDTH),
    )
    bandwidth_bytes_per_second = require_positive_int(
        bandwidth,
        code="DEVICE_BANDWIDTH_INVALID",
        message=f"device {device_id}.bandwidth_bytes_per_second must be a positive integer",
        device_id=device_id,
        path=f"{label}.bandwidth_bytes_per_second",
    )
    active = raw.get("active", True)
    if not isinstance(active, bool):
        raise validation_error(
            "DEVICE_ACTIVE_INVALID",
            f"device {device_id}.active must be a boolean",
            device_id=device_id,
            path=f"{label}.active",
        )
    ignored = {
        "device_id",
        "rack_id",
        "device_type",
        "memory_bytes",
        "compute_weight",
        "compute_capacity",
        "bandwidth_bytes_per_second",
        "bandwidth_bps",
        "active",
    }
    metadata = {key: value for key, value in raw.items() if key not in ignored}
    return Device(
        device_id=device_id,
        rack_id=rack_id,
        device_type=device_type,
        memory_bytes=memory_bytes,
        compute_weight=compute_weight,
        compute_capacity=compute_capacity,
        bandwidth_bytes_per_second=bandwidth_bytes_per_second,
        active=active,
        metadata=metadata,
    )


def parse_device_ledger(payload: Any) -> DeviceLedger:
    if isinstance(payload, list):
        device_values = payload
        rack_values: list[Any] = []
    elif isinstance(payload, dict):
        device_values = _as_list(
            payload.get("devices"), label="devices", code="DEVICES_INVALID"
        )
        rack_values = _optional_list(
            payload.get("racks"), label="racks", code="RACKS_INVALID"
        )
    else:
        raise validation_error(
            "DEVICES_INVALID",
            "device ledger must be an object or an array of devices",
            path="devices",
        )
    if not device_values:
        raise validation_error(
            "DEVICES_EMPTY", "device ledger must contain at least one device", path="devices"
        )
    racks: list[Rack] = []
    rack_ids: set[str] = set()
    for index, raw in enumerate(rack_values):
        rack = _parse_rack(raw, index)
        if rack.rack_id in rack_ids:
            raise validation_error(
                "RACK_DUPLICATE",
                f"duplicate rack id: {rack.rack_id}",
                path=f"racks.{rack.rack_id}",
            )
        rack_ids.add(rack.rack_id)
        racks.append(rack)

    devices: list[Device] = []
    device_ids: set[str] = set()
    for index, raw in enumerate(device_values):
        if not isinstance(raw, dict):
            raise validation_error(
                "DEVICE_INVALID", f"devices[{index}] must be an object", path=f"devices[{index}]"
            )
        rack_id = raw.get("rack_id")
        if rack_id not in rack_ids:
            if isinstance(rack_id, str) and rack_id.strip():
                racks.append(
                    Rack(
                        rack_id=rack_id.strip(),
                        inter_rack_bandwidth_bytes_per_second=DEFAULT_RACK_BANDWIDTH,
                    )
                )
                rack_ids.add(rack_id.strip())
            else:
                raise validation_error(
                    "DEVICE_RACK_INVALID",
                    f"devices[{index}] has an invalid rack_id",
                    path=f"devices[{index}].rack_id",
                )
        device = parse_device(raw, index=index)
        if device.device_id in device_ids:
            raise validation_error(
                "DEVICE_DUPLICATE",
                f"duplicate device id: {device.device_id}",
                device_id=device.device_id,
                path=f"devices.{device.device_id}",
            )
        device_ids.add(device.device_id)
        devices.append(device)
    return DeviceLedger(racks=tuple(racks), devices=tuple(devices))


def load_devices(path: str | Path) -> DeviceLedger:
    return parse_device_ledger(read_json(path, "devices"))


def extract_placement(payload: Any) -> dict[str, str]:
    """Accept either a raw placement object or a CLI success envelope."""
    current = payload
    if isinstance(current, dict) and "data" in current:
        current = current["data"]
    if isinstance(current, dict) and "placement_result" in current:
        current = current["placement_result"]
    if not isinstance(current, dict) or not isinstance(current.get("placement"), dict):
        raise validation_error(
            "PLACEMENT_INPUT_INVALID",
            "placement input must contain a placement object",
            path="placement",
        )
    placement: dict[str, str] = {}
    for shard_id, device_id in current["placement"].items():
        if not isinstance(shard_id, str) or not isinstance(device_id, str):
            raise validation_error(
                "PLACEMENT_INPUT_INVALID",
                "placement entries must map shard ids to device ids",
                path="placement",
                details={"shard_id": shard_id, "device_id": device_id},
            )
        placement[shard_id] = device_id
    return placement


def load_placement(path: str | Path) -> dict[str, str]:
    return extract_placement(read_json(path, "placement"))


def validate_placement(
    project: Project, ledger: DeviceLedger, placement: dict[str, str]
) -> None:
    missing = [shard.shard_id for shard in project.shards if shard.shard_id not in placement]
    unknown = sorted(set(placement) - set(project.shards_by_id))
    if missing or unknown:
        raise validation_error(
            "PLACEMENT_INPUT_INVALID",
            "placement does not cover exactly all shards",
            path="placement",
            details={"missing_shards": missing, "unknown_shards": unknown},
        )
    for shard_id, device_id in placement.items():
        if device_id not in ledger.devices_by_id:
            raise validation_error(
                "PLACEMENT_DEVICE_UNKNOWN",
                f"placement of shard {shard_id} references unknown device {device_id}",
                shard_id=shard_id,
                device_id=device_id,
                path="placement",
            )


def iter_shard_values(payload: Any) -> Iterable[Any]:
    if isinstance(payload, dict):
        return payload.get("shards", [])
    return []
