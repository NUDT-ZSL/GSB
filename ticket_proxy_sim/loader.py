"""Project loading and reference-integrity validation."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .model import (
    REQUEST_TYPE_PRIORITY,
    Entrance,
    Gate,
    Instance,
    OutageWindow,
    PoolConfig,
    Project,
    RequestSpec,
    seconds_to_ticks,
)


@dataclass
class LoadResult:
    project: Project | None
    errors: list[dict[str, Any]] = field(default_factory=list)
    raw_requests: list[dict[str, Any]] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return self.project is not None and not self.errors


class _Validator:
    def __init__(self, source: str) -> None:
        self.source = source
        self.errors: list[dict[str, Any]] = []

    def add(
        self,
        code: str,
        entry_id: str | None,
        field_path: str,
        message: str,
        request_id: str | None = None,
        **extra: Any,
    ) -> None:
        item: dict[str, Any] = {
            "code": code,
            "entry_id": entry_id or "*",
            "field_path": field_path,
            "message": message,
            "source": self.source,
        }
        if request_id is not None:
            item["request_id"] = request_id
        item.update(extra)
        self.errors.append(item)

    def is_number(self, value: Any) -> bool:
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
        )


def _string_id(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def load_project(data: Any, source: str = "<memory>") -> LoadResult:
    validator = _Validator(source)
    raw_requests: list[dict[str, Any]] = []
    if isinstance(data, dict) and isinstance(data.get("requests"), list):
        raw_requests = [
            item if isinstance(item, dict) else {"_non_object": item}
            for item in data["requests"]
        ]

    if not isinstance(data, dict):
        validator.add(
            "INVALID_PROJECT_ROOT",
            "*",
            "$",
            "工程根节点必须是 JSON 对象",
        )
        return LoadResult(None, _sorted_errors(validator.errors), raw_requests)

    entrances_raw = data.get("entrances")
    gates_raw = data.get("gates")
    instances_raw = data.get("instances")
    requests_raw = data.get("requests")
    outages_raw = data.get("outage_events", [])
    policy_raw = data.get("reuse_policy")

    for name, value in (
        ("entrances", entrances_raw),
        ("gates", gates_raw),
        ("instances", instances_raw),
        ("requests", requests_raw),
    ):
        if not isinstance(value, list):
            validator.add(
                "MISSING_OR_INVALID_LIST",
                "*",
                name,
                f"{name} 必须是数组",
            )
    if not isinstance(policy_raw, dict):
        validator.add(
            "MISSING_REUSE_POLICY",
            "*",
            "reuse_policy",
            "缺少连接复用策略对象",
        )
    if not isinstance(outages_raw, list):
        validator.add(
            "INVALID_OUTAGE_LIST",
            "*",
            "outage_events",
            "outage_events 必须是数组",
        )
        outages_raw = []

    entrances: list[Entrance] = []
    entrance_positions: dict[str, int] = {}
    if isinstance(entrances_raw, list):
        for i, raw in enumerate(entrances_raw):
            path = f"entrances[{i}]"
            if not isinstance(raw, dict):
                validator.add("INVALID_ENTRANCE", "*", path, "入口必须是对象")
                continue
            entry_id = raw.get("id")
            entry_key = entry_id if _string_id(entry_id) else "*"
            if not _string_id(entry_id):
                validator.add(
                    "INVALID_ENTRANCE_ID",
                    entry_key,
                    f"{path}.id",
                    "入口 id 必须是非空字符串",
                )
                continue
            if entry_id in entrance_positions:
                validator.add(
                    "DUPLICATE_ENTRANCE_ID",
                    entry_id,
                    f"{path}.id",
                    f"入口 id {entry_id!r} 重复",
                    first_path=f"entrances[{entrance_positions[entry_id]}].id",
                )
                continue
            entrance_positions[entry_id] = i
            gate_ids_raw = raw.get("gate_ids", [])
            if not isinstance(gate_ids_raw, list):
                validator.add(
                    "INVALID_ENTRANCE_GATES",
                    entry_id,
                    f"{path}.gate_ids",
                    "gate_ids 必须是数组",
                )
                gate_ids_raw = []
            gate_ids: list[str] = []
            for j, gate_id in enumerate(gate_ids_raw):
                if not _string_id(gate_id):
                    validator.add(
                        "INVALID_GATE_REFERENCE",
                        entry_id,
                        f"{path}.gate_ids[{j}]",
                        "闸机引用必须是非空字符串",
                    )
                    continue
                if gate_id in gate_ids:
                    validator.add(
                        "DUPLICATE_GATE_REFERENCE",
                        entry_id,
                        f"{path}.gate_ids[{j}]",
                        f"入口重复挂接闸机 {gate_id!r}",
                    )
                    continue
                gate_ids.append(gate_id)
            entrances.append(
                Entrance(
                    id=entry_id,
                    name=str(raw.get("name", entry_id)),
                    gate_ids=tuple(gate_ids),
                )
            )

    gates: list[Gate] = []
    gate_positions: dict[str, int] = {}
    if isinstance(gates_raw, list):
        for i, raw in enumerate(gates_raw):
            path = f"gates[{i}]"
            if not isinstance(raw, dict):
                validator.add("INVALID_GATE", "*", path, "闸机必须是对象")
                continue
            gate_id = raw.get("id")
            entrance_id = raw.get("entrance_id")
            instance_id = raw.get("instance_id")
            entry_key = entrance_id if _string_id(entrance_id) else "*"
            valid = True
            for field_name, value in (
                ("id", gate_id),
                ("entrance_id", entrance_id),
                ("instance_id", instance_id),
            ):
                if not _string_id(value):
                    validator.add(
                        "INVALID_GATE_FIELD",
                        entry_key,
                        f"{path}.{field_name}",
                        f"闸机 {field_name} 必须是非空字符串",
                    )
                    valid = False
            if not _string_id(gate_id):
                valid = False
            elif gate_id in gate_positions:
                validator.add(
                    "DUPLICATE_GATE_ID",
                    entry_key,
                    f"{path}.id",
                    f"闸机 id {gate_id!r} 重复",
                    first_path=f"gates[{gate_positions[gate_id]}].id",
                )
                valid = False
            else:
                gate_positions[gate_id] = i
            if valid:
                gates.append(
                    Gate(
                        id=gate_id,
                        entrance_id=entrance_id,
                        instance_id=instance_id,
                    )
                )

    instances: list[Instance] = []
    instance_positions: dict[str, int] = {}
    if isinstance(instances_raw, list):
        for i, raw in enumerate(instances_raw):
            path = f"instances[{i}]"
            if not isinstance(raw, dict):
                validator.add("INVALID_INSTANCE", "*", path, "实例必须是对象")
                continue
            instance_id = raw.get("id")
            entry_key = _instance_entry_hint(gates, instance_id)
            if not _string_id(instance_id):
                validator.add(
                    "INVALID_INSTANCE_ID",
                    entry_key,
                    f"{path}.id",
                    "实例 id 必须是非空字符串",
                )
                continue
            if instance_id in instance_positions:
                validator.add(
                    "DUPLICATE_INSTANCE_ID",
                    entry_key,
                    f"{path}.id",
                    f"实例 id {instance_id!r} 重复",
                    first_path=f"instances[{instance_positions[instance_id]}].id",
                )
                continue
            instance_positions[instance_id] = i
            weight = raw.get("weight")
            valid_weight = True
            if "weight" not in raw:
                validator.add(
                    "MISSING_WEIGHT",
                    entry_key,
                    f"{path}.weight",
                    f"实例 {instance_id!r} 缺失健康权重",
                )
                valid_weight = False
                weight = 0
            elif not validator.is_number(weight):
                validator.add(
                    "INVALID_WEIGHT",
                    entry_key,
                    f"{path}.weight",
                    "健康权重必须是有限数值",
                )
                valid_weight = False
                weight = 0
            elif float(weight) < 0 or float(weight) != int(weight):
                validator.add(
                    "INVALID_WEIGHT",
                    entry_key,
                    f"{path}.weight",
                    "健康权重必须是非负整数",
                )
                valid_weight = False
                weight = 0
            healthy = raw.get("healthy", True)
            if not isinstance(healthy, bool):
                validator.add(
                    "INVALID_HEALTHY_FLAG",
                    entry_key,
                    f"{path}.healthy",
                    "healthy 必须是布尔值",
                )
                healthy = True
            if valid_weight:
                instances.append(
                    Instance(
                        id=instance_id,
                        name=str(raw.get("name", instance_id)),
                        weight=int(weight),
                        healthy=healthy,
                    )
                )

    instance_by_id = {item.id: item for item in instances}
    entrance_by_id = {item.id: item for item in entrances}
    gate_by_id = {item.id: item for item in gates}

    for i, gate in enumerate(gates):
        if gate.entrance_id not in entrance_by_id:
            validator.add(
                "UNKNOWN_ENTRANCE",
                gate.entrance_id,
                f"gates[{i}].entrance_id",
                f"闸机 {gate.id!r} 引用了未声明入口 {gate.entrance_id!r}",
                gate_id=gate.id,
            )
        else:
            entrance = entrance_by_id[gate.entrance_id]
            if gate.id not in entrance.gate_ids:
                validator.add(
                    "GATE_NOT_ATTACHED_TO_ENTRANCE",
                    gate.entrance_id,
                    f"gates[{i}].id",
                    f"闸机 {gate.id!r} 未出现在入口 {gate.entrance_id!r} 的 gate_ids 中",
                    gate_id=gate.id,
                    related_path=f"entrances[{entrance_positions[gate.entrance_id]}].gate_ids",
                )
        if gate.instance_id not in instance_by_id:
            validator.add(
                "UNKNOWN_INSTANCE",
                gate.entrance_id,
                f"gates[{i}].instance_id",
                f"闸机 {gate.id!r} 引用了未声明核验实例 {gate.instance_id!r}",
                gate_id=gate.id,
            )

    for i, entrance in enumerate(entrances):
        attached = [gate for gate in gates if gate.entrance_id == entrance.id]
        if not entrance.gate_ids or not attached:
            validator.add(
                "ENTRANCE_HAS_NO_GATE",
                entrance.id,
                f"entrances[{entrance_positions[entrance.id]}].gate_ids",
                f"入口 {entrance.id!r} 未挂接任何可用闸机",
            )
        for j, gate_id in enumerate(entrance.gate_ids):
            gate = gate_by_id.get(gate_id)
            if gate is None:
                validator.add(
                    "UNKNOWN_GATE_IN_ENTRANCE",
                    entrance.id,
                    f"entrances[{entrance_positions[entrance.id]}].gate_ids[{j}]",
                    f"入口 {entrance.id!r} 引用了未声明闸机 {gate_id!r}",
                )
            elif gate.entrance_id != entrance.id:
                validator.add(
                    "GATE_ENTRANCE_MISMATCH",
                    entrance.id,
                    f"entrances[{entrance_positions[entrance.id]}].gate_ids[{j}]",
                    f"闸机 {gate_id!r} 归属 {gate.entrance_id!r}，与入口 {entrance.id!r} 不一致",
                )

    if instances and not any(item.weight > 0 for item in instances):
        validator.add(
            "NO_POSITIVE_WEIGHT",
            _first_entry_id(entrances),
            "instances",
            "所有核验实例的健康权重都为 0，无法进行加权转发",
        )

    policy = _parse_policy(validator, policy_raw, entrances)

    outages: list[OutageWindow] = []
    if isinstance(outages_raw, list):
        for i, raw in enumerate(outages_raw):
            path = f"outage_events[{i}]"
            if not isinstance(raw, dict):
                validator.add("INVALID_OUTAGE", "*", path, "瞬断事件必须是对象")
                continue
            instance_id = raw.get("instance_id")
            entry_key = _instance_entry_hint(gates, instance_id)
            if not _string_id(instance_id):
                validator.add(
                    "INVALID_OUTAGE_INSTANCE",
                    entry_key,
                    f"{path}.instance_id",
                    "瞬断事件的 instance_id 必须是非空字符串",
                )
                continue
            if instance_id not in instance_by_id:
                validator.add(
                    "UNKNOWN_OUTAGE_INSTANCE",
                    entry_key,
                    f"{path}.instance_id",
                    f"瞬断事件引用了未声明实例 {instance_id!r}",
                )
                continue
            start = raw.get("start_time")
            end = raw.get("end_time")
            if not validator.is_number(start) or not validator.is_number(end):
                validator.add(
                    "INVALID_OUTAGE_TIME",
                    entry_key,
                    f"{path}.start_time" if not validator.is_number(start) else f"{path}.end_time",
                    "瞬断事件开始、结束时间必须是有限数值",
                )
                continue
            if float(start) < 0 or float(end) <= float(start):
                validator.add(
                    "INVALID_OUTAGE_WINDOW",
                    entry_key,
                    f"{path}.end_time",
                    "瞬断事件必须满足 0 <= start_time < end_time",
                )
                continue
            outages.append(
                OutageWindow(
                    id=str(raw.get("id", f"outage-{i + 1:03d}")),
                    instance_id=instance_id,
                    start_tick=seconds_to_ticks(float(start)),
                    end_tick=seconds_to_ticks(float(end)),
                    reason=str(raw.get("reason", "transient_disconnect")),
                )
            )
    outages.sort(key=lambda item: (item.start_tick, item.instance_id, item.id))

    requests: list[RequestSpec] = []
    if isinstance(requests_raw, list):
        for i, raw in enumerate(requests_raw):
            path = f"requests[{i}]"
            if not isinstance(raw, dict):
                validator.add("INVALID_REQUEST", "*", path, "请求必须是对象")
                continue
            request_id = raw.get("id")
            if not _string_id(request_id):
                validator.add(
                    "INVALID_REQUEST_ID",
                    "*",
                    f"{path}.id",
                    "请求 id 必须是非空字符串",
                    request_id=str(request_id) if request_id is not None else f"request@{i}",
                )
                continue
            entrance_id = raw.get("entrance_id")
            entry_key = entrance_id if _string_id(entrance_id) else "*"
            gate_id = raw.get("gate_id")
            request_type = raw.get("type")
            valid = True
            if entrance_id not in entrance_by_id:
                validator.add(
                    "REQUEST_UNKNOWN_ENTRANCE",
                    entry_key,
                    f"{path}.entrance_id",
                    f"请求 {request_id!r} 引用了未声明入口 {entrance_id!r}",
                    request_id=request_id,
                )
                valid = False
            if gate_id not in gate_by_id:
                validator.add(
                    "REQUEST_UNKNOWN_GATE",
                    entry_key,
                    f"{path}.gate_id",
                    f"请求 {request_id!r} 引用了未声明闸机 {gate_id!r}",
                    request_id=request_id,
                )
                valid = False
            elif _string_id(entrance_id) and gate_by_id[gate_id].entrance_id != entrance_id:
                validator.add(
                    "REQUEST_GATE_ENTRANCE_MISMATCH",
                    entry_key,
                    f"{path}.gate_id",
                    f"请求闸机 {gate_id!r} 不属于入口 {entrance_id!r}",
                    request_id=request_id,
                )
                valid = False
            if request_type not in REQUEST_TYPE_PRIORITY:
                validator.add(
                    "INVALID_REQUEST_TYPE",
                    entry_key,
                    f"{path}.type",
                    f"请求类型 {request_type!r} 不受支持",
                    request_id=request_id,
                    allowed_types=sorted(REQUEST_TYPE_PRIORITY),
                )
                valid = False
            arrival = raw.get("arrival_time")
            if not validator.is_number(arrival) or float(arrival) < 0:
                validator.add(
                    "INVALID_ARRIVAL_TIME",
                    entry_key,
                    f"{path}.arrival_time",
                    "到达时间必须是大于等于 0 的有限数值",
                    request_id=request_id,
                )
                valid = False
            arrival_order = raw.get("arrival_order")
            if (
                not isinstance(arrival_order, int)
                or isinstance(arrival_order, bool)
                or arrival_order < 0
            ):
                validator.add(
                    "INVALID_ARRIVAL_ORDER",
                    entry_key,
                    f"{path}.arrival_order",
                    "到达次序必须是非负整数",
                    request_id=request_id,
                )
                valid = False
            samples_raw = raw.get("instance_delay_samples")
            if not isinstance(samples_raw, dict):
                validator.add(
                    "MISSING_DELAY_SAMPLES",
                    entry_key,
                    f"{path}.instance_delay_samples",
                    "请求必须提供按实例划分的处理时延采样",
                    request_id=request_id,
                )
                valid = False
                samples_raw = {}
            delay_samples: dict[str, int] = {}
            for instance_id in sorted(instance_by_id):
                sample_path = f"{path}.instance_delay_samples.{instance_id}"
                if instance_id not in samples_raw:
                    validator.add(
                        "MISSING_DELAY_SAMPLE",
                        entry_key,
                        sample_path,
                        f"请求 {request_id!r} 缺少实例 {instance_id!r} 的处理时延采样",
                        request_id=request_id,
                    )
                    valid = False
                    continue
                sample = samples_raw[instance_id]
                if not validator.is_number(sample) or float(sample) < 0:
                    validator.add(
                        "INVALID_DELAY_SAMPLE",
                        entry_key,
                        sample_path,
                        "处理时延采样必须是大于等于 0 的有限数值",
                        request_id=request_id,
                    )
                    valid = False
                    continue
                delay_samples[instance_id] = seconds_to_ticks(float(sample))
            if valid:
                requests.append(
                    RequestSpec(
                        id=request_id,
                        arrival_tick=seconds_to_ticks(float(arrival)),
                        arrival_order=arrival_order,
                        entrance_id=entrance_id,
                        gate_id=gate_id,
                        request_type=request_type,
                        delay_samples=delay_samples,
                        input_index=i,
                    )
                )

    _check_duplicate_request_ids(validator, requests_raw, requests)

    if validator.errors:
        return LoadResult(None, _sorted_errors(validator.errors), raw_requests)

    project = Project(
        schema_version=int(data.get("schema_version", 1))
        if isinstance(data.get("schema_version", 1), int)
        else 1,
        name=str(data.get("name", "ticket-proxy-project")),
        seed=int(data["seed"]) if isinstance(data.get("seed"), int) else None,
        entrances=tuple(entrances),
        gates=tuple(gates),
        instances=tuple(instances),
        requests=tuple(requests),
        outages=tuple(outages),
        policy=policy,
    )
    return LoadResult(project, [], raw_requests)


def _parse_policy(
    validator: _Validator,
    raw: Any,
    entrances: list[Entrance],
) -> PoolConfig:
    entry_id = _first_entry_id(entrances)
    if not isinstance(raw, dict):
        raw = {}

    def positive_int(field_name: str, default: int) -> int:
        value = raw.get(field_name)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            validator.add(
                "INVALID_REUSE_LIMIT",
                entry_id,
                f"reuse_policy.{field_name}",
                f"{field_name} 必须是大于等于 1 的整数",
            )
            return default
        return value

    def non_negative_seconds(field_name: str, default: int, strictly_positive: bool) -> int:
        value = raw.get(field_name)
        if not validator.is_number(value):
            validator.add(
                "INVALID_POLICY_DURATION",
                entry_id,
                f"reuse_policy.{field_name}",
                f"{field_name} 必须是有限秒数",
            )
            return default
        amount = float(value)
        if (strictly_positive and amount <= 0) or (not strictly_positive and amount < 0):
            comparator = "大于 0" if strictly_positive else "大于等于 0"
            validator.add(
                "INVALID_POLICY_DURATION",
                entry_id,
                f"reuse_policy.{field_name}",
                f"{field_name} 必须{comparator}",
            )
            return default
        return seconds_to_ticks(amount)

    max_idle = positive_int("max_idle_connections", 1)
    max_concurrent = positive_int("max_concurrent_per_connection", 1)
    idle_timeout = non_negative_seconds("idle_timeout_seconds", 0, False)
    deadline = non_negative_seconds("verify_deadline_seconds", 1_000_000, True)
    penalty = non_negative_seconds("reroute_penalty_seconds", 500_000, False)
    return PoolConfig(
        max_idle_connections=max_idle,
        max_concurrent_per_connection=max_concurrent,
        idle_timeout_tick=idle_timeout,
        verify_deadline_tick=deadline,
        reroute_penalty_tick=penalty,
    )


def _check_duplicate_request_ids(
    validator: _Validator,
    raw_requests: Any,
    requests: list[RequestSpec],
) -> None:
    positions: dict[str, int] = {}
    if isinstance(raw_requests, list):
        for i, raw in enumerate(raw_requests):
            if not isinstance(raw, dict):
                continue
            request_id = raw.get("id")
            if not _string_id(request_id):
                continue
            if request_id in positions:
                validator.add(
                    "DUPLICATE_REQUEST_ID",
                    str(raw.get("entrance_id", "*")),
                    f"requests[{i}].id",
                    f"请求 id {request_id!r} 重复",
                    request_id=request_id,
                    first_path=f"requests[{positions[request_id]}].id",
                )
            else:
                positions[request_id] = i


def _instance_entry_hint(gates: list[Gate], instance_id: Any) -> str:
    if not _string_id(instance_id):
        return "*"
    entries = sorted(
        {
            gate.entrance_id
            for gate in gates
            if gate.instance_id == instance_id and _string_id(gate.entrance_id)
        }
    )
    return entries[0] if entries else "*"


def _first_entry_id(entrances: list[Entrance]) -> str:
    return entrances[0].id if entrances else "*"


def _sorted_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        errors,
        key=lambda item: (
            str(item.get("field_path", "")),
            str(item.get("code", "")),
            str(item.get("request_id", "")),
            str(item.get("message", "")),
        ),
    )

