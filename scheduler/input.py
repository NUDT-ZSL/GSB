"""Loading, validation, stable aggregation and scenario construction."""

from __future__ import annotations

import json
from collections import OrderedDict
from pathlib import Path

from .errors import ValidationError
from .models import (
    ConfigChange,
    DeviceConfig,
    Request,
    ScenarioConfig,
    SimulationConfig,
    TenantConfig,
)


CHANGE_FIELDS = {
    "iops_limit",
    "bandwidth_limit_mbps",
    "weight",
    "priority",
}


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _require_positive_number(errors, value, label):
    if not _is_number(value) or value <= 0:
        errors.append(f"{label} must be a positive number")


def _require_positive_int(errors, value, label):
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        errors.append(f"{label} must be a positive integer")


def _require_nonnegative_int(errors, value, label):
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        errors.append(f"{label} must be a non-negative integer")


def parse_config(raw: dict) -> ScenarioConfig:
    errors: list[str] = []
    if not isinstance(raw, dict):
        raise ValidationError(["configuration root must be a JSON object"])

    schema_version = raw.get("schema_version", 1)
    if schema_version != 1:
        errors.append("schema_version must be 1")

    device_raw = raw.get("device")
    if not isinstance(device_raw, dict):
        errors.append("device must be an object")
        device_raw = {}

    name = device_raw.get("name", "blockdevice")
    if not isinstance(name, str) or not name.strip():
        errors.append("device.name must be a non-empty string")

    queue_depth = device_raw.get("queue_depth")
    _require_positive_int(errors, queue_depth, "device.queue_depth")
    block_size_kb = device_raw.get("block_size_kb")
    _require_positive_number(errors, block_size_kb, "device.block_size_kb")
    service_iops = device_raw.get("service_iops")
    _require_positive_number(errors, service_iops, "device.service_iops")
    service_bw = device_raw.get("service_bandwidth_mbps")
    _require_positive_number(
        errors, service_bw, "device.service_bandwidth_mbps"
    )

    priority_min = device_raw.get("priority_min", 0)
    priority_max = device_raw.get("priority_max", 3)
    for label, value in (
        ("device.priority_min", priority_min),
        ("device.priority_max", priority_max),
    ):
        if not isinstance(value, int) or isinstance(value, bool):
            errors.append(f"{label} must be an integer")
    if (
        isinstance(priority_min, int)
        and isinstance(priority_max, int)
        and priority_min > priority_max
    ):
        errors.append("device.priority_min must not exceed device.priority_max")

    simulation_raw = raw.get("simulation", {})
    if not isinstance(simulation_raw, dict):
        errors.append("simulation must be an object")
        simulation_raw = {}

    stats_window_ms = simulation_raw.get("stats_window_ms", 1000)
    _require_positive_int(errors, stats_window_ms, "simulation.stats_window_ms")
    overlimit_windows = simulation_raw.get("overlimit_windows", 2)
    _require_positive_int(
        errors, overlimit_windows, "simulation.overlimit_windows"
    )
    recovery_windows = simulation_raw.get("recovery_windows", 2)
    _require_positive_int(
        errors, recovery_windows, "simulation.recovery_windows"
    )
    recovery_ratio = simulation_raw.get("recovery_usage_ratio", 0.7)
    if not _is_number(recovery_ratio) or not 0 <= recovery_ratio <= 1:
        errors.append(
            "simulation.recovery_usage_ratio must be a number in [0, 1]"
        )
    starvation_threshold_ms = simulation_raw.get("starvation_threshold_ms", 5000)
    _require_nonnegative_int(
        errors,
        starvation_threshold_ms,
        "simulation.starvation_threshold_ms",
    )
    max_pending_requests = simulation_raw.get("max_pending_requests", 64)
    _require_positive_int(
        errors, max_pending_requests, "simulation.max_pending_requests"
    )
    max_queue_wait_ms = simulation_raw.get("max_queue_wait_ms", 30000)
    _require_positive_int(
        errors, max_queue_wait_ms, "simulation.max_queue_wait_ms"
    )

    tenants_raw = raw.get("tenants")
    if not isinstance(tenants_raw, list) or not tenants_raw:
        errors.append("tenants must be a non-empty array")
        tenants_raw = []

    tenants: list[TenantConfig] = []
    seen_tenants: set[str] = set()
    for index, tenant_raw in enumerate(tenants_raw):
        prefix = f"tenants[{index}]"
        if not isinstance(tenant_raw, dict):
            errors.append(f"{prefix} must be an object")
            continue
        tenant_id = tenant_raw.get("tenant_id")
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            errors.append(f"{prefix}.tenant_id must be a non-empty string")
            tenant_id = ""
        elif tenant_id in seen_tenants:
            errors.append(f"duplicate tenant_id: {tenant_id}")
        else:
            seen_tenants.add(tenant_id)

        iops_limit = tenant_raw.get("iops_limit")
        _require_positive_number(errors, iops_limit, f"{prefix}.iops_limit")
        bandwidth_limit = tenant_raw.get("bandwidth_limit_mbps")
        _require_positive_number(
            errors, bandwidth_limit, f"{prefix}.bandwidth_limit_mbps"
        )
        weight = tenant_raw.get("weight")
        _require_positive_number(errors, weight, f"{prefix}.weight")
        priority = tenant_raw.get("priority")
        if not isinstance(priority, int) or isinstance(priority, bool):
            errors.append(f"{prefix}.priority must be an integer")
        elif isinstance(priority_min, int) and isinstance(priority_max, int):
            if not priority_min <= priority <= priority_max:
                errors.append(
                    f"{prefix}.priority must be in "
                    f"[{priority_min}, {priority_max}]"
                )
        burst_window_ms = tenant_raw.get("burst_window_ms")
        _require_positive_int(
            errors, burst_window_ms, f"{prefix}.burst_window_ms"
        )

        if _is_number(iops_limit) and _is_number(service_iops):
            if iops_limit > service_iops:
                errors.append(
                    f"{prefix}.iops_limit must not exceed device.service_iops"
                )
        if _is_number(bandwidth_limit) and _is_number(service_bw):
            if bandwidth_limit > service_bw:
                errors.append(
                    f"{prefix}.bandwidth_limit_mbps must not exceed "
                    "device.service_bandwidth_mbps"
                )

        if tenant_id:
            tenants.append(
                TenantConfig(
                    tenant_id=tenant_id,
                    iops_limit=float(iops_limit)
                    if _is_number(iops_limit)
                    else 1.0,
                    bandwidth_limit_mbps=float(bandwidth_limit)
                    if _is_number(bandwidth_limit)
                    else 1.0,
                    weight=float(weight) if _is_number(weight) else 1.0,
                    priority=priority if isinstance(priority, int) else 0,
                    burst_window_ms=burst_window_ms
                    if isinstance(burst_window_ms, int)
                    else 1,
                )
            )

    if errors:
        raise ValidationError(errors)

    return ScenarioConfig(
        schema_version=1,
        device=DeviceConfig(
            name=name,
            queue_depth=queue_depth,
            block_size_kb=float(block_size_kb),
            service_iops=float(service_iops),
            service_bandwidth_mbps=float(service_bw),
            priority_min=priority_min,
            priority_max=priority_max,
        ),
        simulation=SimulationConfig(
            stats_window_ms=stats_window_ms,
            overlimit_windows=overlimit_windows,
            recovery_windows=recovery_windows,
            recovery_usage_ratio=float(recovery_ratio),
            starvation_threshold_ms=starvation_threshold_ms,
            max_pending_requests=max_pending_requests,
            max_queue_wait_ms=max_queue_wait_ms,
        ),
        tenants=tuple(tenants),
    )


def parse_requests(raw, known_tenants: set[str]) -> list[Request]:
    errors: list[str] = []
    if isinstance(raw, dict):
        raw_requests = raw.get("requests")
    else:
        raw_requests = raw
    if not isinstance(raw_requests, list):
        raise ValidationError(["requests must be an array or an object with requests"])

    requests: list[Request] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw_requests):
        prefix = f"requests[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix} must be an object")
            continue
        request_id = item.get("request_id")
        if not isinstance(request_id, str) or not request_id.strip():
            errors.append(f"{prefix}.request_id must be a non-empty string")
            request_id = ""
        elif request_id in seen_ids:
            errors.append(f"duplicate request_id: {request_id}")
        else:
            seen_ids.add(request_id)

        tenant_id = item.get("tenant_id")
        if not isinstance(tenant_id, str) or not tenant_id:
            errors.append(f"{prefix}.tenant_id must be a non-empty string")
        elif tenant_id not in known_tenants:
            errors.append(f"{prefix}.tenant_id is not declared: {tenant_id}")

        arrival_ms = item.get("arrival_ms")
        _require_nonnegative_int(errors, arrival_ms, f"{prefix}.arrival_ms")
        blocks = item.get("blocks")
        _require_positive_int(errors, blocks, f"{prefix}.blocks")
        op = item.get("op", item.get("read_write"))
        if op not in {"read", "write"}:
            errors.append(f"{prefix}.op must be read or write")

        if request_id:
            requests.append(
                Request(
                    request_id=request_id,
                    tenant_id=tenant_id if isinstance(tenant_id, str) else "",
                    arrival_ms=arrival_ms if isinstance(arrival_ms, int) else 0,
                    blocks=blocks if isinstance(blocks, int) else 1,
                    op=op if isinstance(op, str) else "",
                    input_order=index,
                )
            )

    if errors:
        raise ValidationError(errors)
    return requests


def parse_config_changes(raw, config: ScenarioConfig) -> list[ConfigChange]:
    if raw is None:
        return []
    if isinstance(raw, dict):
        raw_changes = raw.get("changes")
    else:
        raw_changes = raw
    if not isinstance(raw_changes, list):
        raise ValidationError(["changes must be an array or an object with changes"])

    known_tenants = {tenant.tenant_id for tenant in config.tenants}
    errors: list[str] = []
    changes: list[ConfigChange] = []
    for index, item in enumerate(raw_changes):
        prefix = f"changes[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix} must be an object")
            continue
        at_ms = item.get("at_ms")
        _require_nonnegative_int(errors, at_ms, f"{prefix}.at_ms")
        tenant_id = item.get("tenant_id")
        if tenant_id not in known_tenants:
            errors.append(f"{prefix}.tenant_id is not declared: {tenant_id}")
        field = item.get("field")
        if field not in CHANGE_FIELDS:
            errors.append(
                f"{prefix}.field must be one of {sorted(CHANGE_FIELDS)}"
            )
        value = item.get("value")
        if field in {"iops_limit", "bandwidth_limit_mbps", "weight"}:
            _require_positive_number(errors, value, f"{prefix}.value")
        elif field == "priority":
            if not isinstance(value, int) or isinstance(value, bool):
                errors.append(f"{prefix}.value must be an integer priority")
            elif not (
                config.device.priority_min
                <= value
                <= config.device.priority_max
            ):
                errors.append(
                    f"{prefix}.value must be in "
                    f"[{config.device.priority_min}, "
                    f"{config.device.priority_max}]"
                )
        if (
            field == "iops_limit"
            and _is_number(value)
            and value > config.device.service_iops
        ):
            errors.append(
                f"{prefix}.value must not exceed device.service_iops"
            )
        if (
            field == "bandwidth_limit_mbps"
            and _is_number(value)
            and value > config.device.service_bandwidth_mbps
        ):
            errors.append(
                f"{prefix}.value must not exceed "
                "device.service_bandwidth_mbps"
            )
        if isinstance(at_ms, int) and tenant_id in known_tenants:
            changes.append(
                ConfigChange(
                    at_ms=at_ms,
                    tenant_id=tenant_id,
                    field=field if isinstance(field, str) else "",
                    value=value,
                    change_order=index,
                )
            )

    if errors:
        raise ValidationError(errors)
    return changes


def aggregate_requests(
    requests: list[Request], config: ScenarioConfig
) -> OrderedDict[str, list[Request]]:
    """Group requests by declared tenant while preserving input order."""

    groups: OrderedDict[str, list[Request]] = OrderedDict(
        (tenant.tenant_id, []) for tenant in config.tenants
    )
    for request in requests:
        groups[request.tenant_id].append(request)
    return groups


def merge_requests(
    base: list[Request], appended: list[Request], base_order_offset: int
) -> list[Request]:
    reordered = [
        Request(
            request_id=item.request_id,
            tenant_id=item.tenant_id,
            arrival_ms=item.arrival_ms,
            blocks=item.blocks,
            op=item.op,
            input_order=base_order_offset + index,
        )
        for index, item in enumerate(appended)
    ]
    return sorted(base + reordered, key=lambda item: item.input_order)


def _load_json(path: str | Path):
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise ValidationError([f"cannot read {path}: {exc}"]) from exc
    except json.JSONDecodeError as exc:
        raise ValidationError([f"invalid JSON in {path}: {exc}"]) from exc


def load_config(path: str | Path) -> ScenarioConfig:
    return parse_config(_load_json(path))


def load_requests(path: str | Path, config: ScenarioConfig) -> list[Request]:
    known = {tenant.tenant_id for tenant in config.tenants}
    return parse_requests(_load_json(path), known)


def load_changes(path: str | Path | None, config: ScenarioConfig) -> list[ConfigChange]:
    if path is None:
        return []
    return parse_config_changes(_load_json(path), config)


def load_scenario(
    config_path: str | Path,
    requests_path: str | Path,
    changes_path: str | Path | None = None,
) -> tuple[ScenarioConfig, list[Request], list[ConfigChange]]:
    config = load_config(config_path)
    requests = load_requests(requests_path, config)
    changes = load_changes(changes_path, config)
    return config, requests, changes
