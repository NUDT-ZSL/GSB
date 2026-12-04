"""Input parsing, numbered validation, and normalized scenario loading."""

from __future__ import annotations

import json
from pathlib import Path
from fractions import Fraction
from typing import Any

from .model import (
    Device,
    Edge,
    MaintenanceEvent,
    Node,
    Package,
    Scenario,
    fraction,
    positive_fraction,
    positive_int,
)
from .routing import has_path


class ScenarioValidationError(Exception):
    def __init__(self, errors: list[dict[str, Any]], warnings: list[dict[str, Any]] | None = None):
        super().__init__(f"场景校验失败，共 {len(errors)} 条错误")
        self.errors = errors
        self.warnings = warnings or []


def _error(entry: str, code: str, message: str, item_id: str | None = None) -> dict[str, Any]:
    return {"entry": entry, "item_id": item_id, "code": code, "message": message}


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_scenario(path: str | Path) -> Scenario:
    scenario, errors, _warnings = load_validation_report(path)
    if errors:
        raise ScenarioValidationError(errors, _warnings)
    assert scenario is not None
    return scenario


def load_validation_report(path: str | Path) -> tuple[Scenario | None, list[dict[str, Any]], list[dict[str, Any]]]:
    root = Path(path)
    data: dict[str, Any]
    source_path = str(root)

    if root.is_dir():
        combined = root / "scenario.json"
        if combined.exists():
            data = _read_json(combined)
        else:
            topology_path = root / "topology.json"
            packages_path = root / "packages.json"
            events_path = root / "events.json"
            topology = _read_json(topology_path) if topology_path.exists() else {}
            packages_doc = _read_json(packages_path) if packages_path.exists() else {}
            events_doc = _read_json(events_path) if events_path.exists() else {}
            data = dict(topology)
            if isinstance(packages_doc, dict):
                data["packages"] = packages_doc.get("packages", packages_doc)
            else:
                data["packages"] = packages_doc
            if isinstance(events_doc, dict):
                data["events"] = events_doc.get("events", events_doc)
            else:
                data["events"] = events_doc
            if "truth" in topology:
                data["truth"] = topology["truth"]
        source_path = str(root)
    elif root.is_file():
        data = _read_json(root)
        if isinstance(data, dict) and isinstance(data.get("scenario"), dict):
            data = data["scenario"]
    else:
        return None, [_error("input", "INPUT_NOT_FOUND", f"输入路径不存在: {root}")], []

    if not isinstance(data, dict):
        return None, [_error("input", "INVALID_DOCUMENT", "场景根节点必须是 JSON 对象")], []

    return validate_data(data, source_path=source_path)


def validate_scenario(data: dict[str, Any]) -> tuple[Scenario, list[dict[str, Any]], list[dict[str, Any]]]:
    scenario, errors, warnings = validate_data(data)
    if errors or scenario is None:
        raise ScenarioValidationError(errors, warnings)
    return scenario, errors, warnings


def validate_data(
    data: dict[str, Any], *, source_path: str | None = None
) -> tuple[Scenario | None, list[dict[str, Any]], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    raw_nodes = data.get("nodes", [])
    raw_edges = data.get("edges", [])
    raw_packages = data.get("packages", [])
    raw_events = data.get("events", [])
    raw_devices = data.get("devices", [])

    if not isinstance(raw_nodes, list):
        errors.append(_error("nodes", "INVALID_LIST", "nodes 必须是数组"))
        raw_nodes = []
    if not isinstance(raw_edges, list):
        errors.append(_error("edges", "INVALID_LIST", "edges 必须是数组"))
        raw_edges = []
    if not isinstance(raw_packages, list):
        errors.append(_error("packages", "INVALID_LIST", "packages 必须是数组"))
        raw_packages = []
    if not isinstance(raw_events, list):
        errors.append(_error("events", "INVALID_LIST", "events 必须是数组"))
        raw_events = []
    if not isinstance(raw_devices, list):
        errors.append(_error("devices", "INVALID_LIST", "devices 必须是数组"))
        raw_devices = []

    nodes: dict[str, Node] = {}
    for index, raw in enumerate(raw_nodes, start=1):
        entry = f"nodes[{index}]"
        if not isinstance(raw, dict):
            errors.append(_error(entry, "INVALID_ITEM", "节点条目必须是对象"))
            continue
        node_id = raw.get("id")
        if node_id is None or str(node_id).strip() == "":
            errors.append(_error(entry, "MISSING_ID", "节点缺少 id"))
            continue
        node_id = str(node_id)
        if node_id in nodes:
            errors.append(_error(entry, "DUPLICATE_ID", f"节点 id 重复: {node_id}", node_id))
            continue
        node = Node(
            id=node_id,
            name=str(raw.get("name", "")),
            kind=str(raw.get("kind", "junction")),
        )
        embedded_device = raw.get("device")
        if embedded_device is not None:
            device = _parse_device(embedded_device, entry, node_id, errors, warnings)
            if device is not None:
                node.device = device
        nodes[node_id] = node

    devices: dict[str, Device] = {
        node.device.id: node.device for node in nodes.values() if node.device is not None
    }

    for index, raw in enumerate(raw_devices, start=1):
        entry = f"devices[{index}]"
        if not isinstance(raw, dict):
            errors.append(_error(entry, "INVALID_ITEM", "设备条目必须是对象"))
            continue
        device = _parse_device(raw, entry, raw.get("node") or raw.get("node_id"), errors, warnings)
        if device is None:
            continue
        if device.id in devices:
            errors.append(_error(entry, "DUPLICATE_ID", f"设备 id 重复: {device.id}", device.id))
            continue
        target_node_id = device.node_id
        if target_node_id not in nodes:
            errors.append(
                _error(entry, "MISSING_ENDPOINT", f"设备 {device.id} 引用的节点不存在: {target_node_id}", device.id)
            )
            continue
        if nodes[target_node_id].device is not None and nodes[target_node_id].device.id != device.id:
            errors.append(
                _error(entry, "DUPLICATE_DEVICE", f"节点 {target_node_id} 已绑定设备 {nodes[target_node_id].device.id}")
            )
            continue
        nodes[target_node_id].device = device
        devices[device.id] = device

    edges: dict[str, Edge] = {}
    for index, raw in enumerate(raw_edges, start=1):
        entry = f"edges[{index}]"
        if not isinstance(raw, dict):
            errors.append(_error(entry, "INVALID_ITEM", "边条目必须是对象"))
            continue
        edge_id = raw.get("id")
        if edge_id is None or str(edge_id).strip() == "":
            errors.append(_error(entry, "MISSING_ID", "边缺少 id"))
            continue
        edge_id = str(edge_id)
        if edge_id in edges:
            errors.append(_error(entry, "DUPLICATE_ID", f"边 id 重复: {edge_id}", edge_id))
            continue
        source = raw.get("from", raw.get("source"))
        target = raw.get("to", raw.get("target"))
        if source is None or str(source).strip() == "":
            errors.append(_error(entry, "MISSING_ENDPOINT", f"边 {edge_id} 缺少起点 from", edge_id))
        elif str(source) not in nodes:
            errors.append(_error(entry, "MISSING_ENDPOINT", f"边 {edge_id} 起点不存在: {source}", edge_id))
        if target is None or str(target).strip() == "":
            errors.append(_error(entry, "MISSING_ENDPOINT", f"边 {edge_id} 缺少终点 to", edge_id))
        elif str(target) not in nodes:
            errors.append(_error(entry, "MISSING_ENDPOINT", f"边 {edge_id} 终点不存在: {target}", edge_id))
        if source is not None and target is not None and str(source) == str(target):
            errors.append(_error(entry, "SELF_LOOP", f"边 {edge_id} 的起点和终点相同", edge_id))

        length = _parse_positive(raw.get("length"), entry, edge_id, "length", errors)
        speed = _parse_positive(raw.get("speed"), entry, edge_id, "speed", errors)
        capacity = _parse_capacity(raw.get("capacity"), entry, edge_id, errors)
        if length is not None and speed is not None and speed > 0:
            travel = length / speed
            if travel <= 0:
                errors.append(_error(entry, "INCONSISTENT_PARAMETER", f"边 {edge_id} 的通行时间非正", edge_id))
        if not errors or all(e["entry"] != entry for e in errors):
            pass
        if length is None or speed is None or capacity is None or source is None or target is None:
            continue
        if str(source) not in nodes or str(target) not in nodes or str(source) == str(target):
            continue
        edges[edge_id] = Edge(
            id=edge_id,
            source=str(source),
            target=str(target),
            length=length,
            speed=speed,
            capacity=capacity,
            name=str(raw.get("name", "")),
        )

    packages: list[Package] = []
    seen_package_ids: set[str] = set()
    for index, raw in enumerate(raw_packages, start=1):
        entry = f"packages[{index}]"
        if not isinstance(raw, dict):
            errors.append(_error(entry, "INVALID_ITEM", "包裹条目必须是对象"))
            continue
        package_id = raw.get("id")
        if package_id is None or str(package_id).strip() == "":
            errors.append(_error(entry, "MISSING_ID", "包裹缺少 id"))
            continue
        package_id = str(package_id)
        if package_id in seen_package_ids:
            errors.append(_error(entry, "DUPLICATE_ID", f"包裹 id 重复: {package_id}", package_id))
            continue
        seen_package_ids.add(package_id)

        release = _parse_time(raw.get("arrival_time", raw.get("release_time", raw.get("time"))), entry, package_id, "到达时刻", errors)
        origin = raw.get("origin", raw.get("from", "SRC"))
        destination = raw.get("destination", raw.get("to"))
        if origin is None or str(origin).strip() == "":
            errors.append(_error(entry, "MISSING_ORIGIN", f"包裹 {package_id} 缺少 origin", package_id))
            origin = None
        elif str(origin) not in nodes:
            errors.append(_error(entry, "MISSING_ENDPOINT", f"包裹 {package_id} 的起点不存在: {origin}", package_id))
        if destination is None or str(destination).strip() == "":
            errors.append(_error(entry, "MISSING_DESTINATION", f"包裹 {package_id} 缺少 destination", package_id))
            destination = None
        elif str(destination) not in nodes:
            errors.append(_error(entry, "MISSING_ENDPOINT", f"包裹 {package_id} 的目的地不存在: {destination}", package_id))
        elif origin is not None and str(origin) in nodes and not has_path(edges, str(origin), str(destination)):
            errors.append(
                _error(
                    entry,
                    "DESTINATION_UNREACHABLE",
                    f"包裹 {package_id} 从 {origin} 到 {destination} 不存在有向可达路径",
                    package_id,
                )
            )

        priority_raw = raw.get("priority", 3)
        try:
            priority = positive_int(priority_raw, "priority")
            if priority > 10:
                warnings.append(_error(entry, "PRIORITY_RANGE", f"包裹 {package_id} 优先级较大，建议使用 1-5（1 最高）", package_id))
        except ValueError as exc:
            errors.append(_error(entry, "INVALID_PRIORITY", str(exc), package_id))
            priority = 3

        deadline = None
        if raw.get("deadline") is not None:
            deadline = _parse_time(raw.get("deadline"), entry, package_id, "承诺截止时刻", errors)
            if deadline is not None and release is not None and deadline <= release:
                errors.append(_error(entry, "INVALID_DEADLINE", f"包裹 {package_id} 的 deadline 必须晚于到达时刻", package_id))
        elif raw.get("promise_duration") is not None and release is not None:
            try:
                deadline = release + positive_fraction(raw.get("promise_duration"), "promise_duration")
            except ValueError as exc:
                errors.append(_error(entry, "INVALID_DEADLINE", str(exc), package_id))

        if release is None:
            continue
        packages.append(
            Package(
                id=package_id,
                release_time=release,
                origin=str(origin) if origin is not None else "",
                destination=str(destination) if destination is not None else "",
                priority=priority,
                deadline=deadline,
                metadata={k: v for k, v in raw.items() if k not in {"id", "arrival_time", "release_time", "time", "origin", "from", "destination", "to", "priority", "deadline", "promise_duration"}},
            )
        )

    events: list[MaintenanceEvent] = []
    seen_event_ids: set[str] = set()
    for index, raw in enumerate(raw_events, start=1):
        entry = f"events[{index}]"
        if not isinstance(raw, dict):
            errors.append(_error(entry, "INVALID_ITEM", "事件条目必须是对象"))
            continue
        event_id = raw.get("id")
        if event_id is None or str(event_id).strip() == "":
            errors.append(_error(entry, "MISSING_ID", "事件缺少 id"))
            continue
        event_id = str(event_id)
        if event_id in seen_event_ids:
            errors.append(_error(entry, "DUPLICATE_ID", f"事件 id 重复: {event_id}", event_id))
            continue
        seen_event_ids.add(event_id)
        event_type = str(raw.get("type", "maintenance"))
        if event_type not in {"failure", "maintenance"}:
            warnings.append(_error(entry, "EVENT_TYPE", f"事件 {event_id} 类型 {event_type} 按 maintenance/failure 统一处理", event_id))
        device_id = raw.get("device_id", raw.get("device"))
        if device_id is None or str(device_id).strip() == "":
            errors.append(_error(entry, "MISSING_DEVICE", f"事件 {event_id} 缺少 device_id", event_id))
        elif str(device_id) not in devices:
            errors.append(_error(entry, "DEVICE_NOT_FOUND", f"事件 {event_id} 引用的设备不存在: {device_id}", event_id))
        start = _parse_time(raw.get("start"), entry, event_id, "开始时刻", errors)
        end = _parse_time(raw.get("end"), entry, event_id, "结束时刻", errors)
        if start is not None and end is not None and end <= start:
            errors.append(_error(entry, "INVALID_WINDOW", f"事件 {event_id} 的 end 必须晚于 start", event_id))
        if start is None or end is None or device_id is None or str(device_id) not in devices:
            continue
        events.append(
            MaintenanceEvent(
                id=event_id,
                type=event_type,
                device_id=str(device_id),
                start=start,
                end=end,
                reason=str(raw.get("reason", "")),
            )
        )

    if errors:
        return None, errors, warnings

    scenario = Scenario(
        name=str(data.get("name", "未命名场景")),
        nodes=nodes,
        edges=edges,
        packages=packages,
        events=events,
        seed=data.get("seed"),
        truth=data.get("truth") if isinstance(data.get("truth"), dict) else None,
        source_path=source_path,
        raw=data,
    )
    return scenario, errors, warnings


def _parse_device(
    raw: dict[str, Any],
    entry: str,
    fallback_node: str | Any,
    errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> Device | None:
    device_id = raw.get("id")
    if device_id is None or str(device_id).strip() == "":
        errors.append(_error(entry, "MISSING_ID", "分拣设备缺少 id"))
        return None
    device_id = str(device_id)
    node_id = raw.get("node_id", raw.get("node", fallback_node))
    if node_id is None or str(node_id).strip() == "":
        errors.append(_error(entry, "MISSING_ENDPOINT", f"设备 {device_id} 缺少绑定节点", device_id))
        return None
    node_id = str(node_id)
    try:
        rate = positive_fraction(raw.get("rate", raw.get("processing_rate", 1)), "rate")
    except ValueError as exc:
        errors.append(_error(entry, "INVALID_RATE", str(exc), device_id))
        return None
    try:
        capacity = positive_int(raw.get("capacity", 8), "capacity")
    except ValueError as exc:
        errors.append(_error(entry, "INVALID_CAPACITY", str(exc), device_id))
        capacity = 8
    try:
        priority = positive_int(raw.get("priority", 1), "priority")
    except ValueError as exc:
        warnings.append(_error(entry, "INVALID_PRIORITY", str(exc), device_id))
        priority = 1
    queue_mode = str(raw.get("queue_mode", "priority"))
    if queue_mode not in {"priority", "fifo", "aging"}:
        warnings.append(_error(entry, "UNKNOWN_QUEUE_MODE", f"设备 {device_id} queue_mode={queue_mode}，按 priority 处理", device_id))
        queue_mode = "priority"
    return Device(
        id=device_id,
        node_id=node_id,
        rate=rate,
        capacity=capacity,
        priority=priority,
        queue_mode=queue_mode,
        name=str(raw.get("name", "")),
    )


def _parse_positive(value: Any, entry: str, item_id: str, field: str, errors: list[dict[str, Any]]) -> Fraction | None:
    if value is None:
        errors.append(_error(entry, "MISSING_PARAMETER", f"边 {item_id} 缺少 {field}", item_id))
        return None
    try:
        result = positive_fraction(value, field)
    except ValueError as exc:
        errors.append(_error(entry, "INVALID_PARAMETER", f"边 {item_id} 的 {field} 非法: {exc}", item_id))
        return None
    return result


def _parse_capacity(value: Any, entry: str, item_id: str, errors: list[dict[str, Any]]) -> int | None:
    if value is None:
        errors.append(_error(entry, "MISSING_CAPACITY", f"边 {item_id} 缺少 capacity", item_id))
        return None
    try:
        return positive_int(value, "capacity")
    except ValueError as exc:
        errors.append(_error(entry, "INVALID_CAPACITY", f"边 {item_id} 的 capacity 必须是正整数: {exc}", item_id))
        return None


def _parse_time(value: Any, entry: str, item_id: str, field: str, errors: list[dict[str, Any]]) -> Fraction | None:
    if value is None:
        errors.append(_error(entry, "MISSING_TIME", f"{item_id} 缺少 {field}", item_id))
        return None
    try:
        result = fraction(value, field)
    except ValueError as exc:
        errors.append(_error(entry, "INVALID_TIME", str(exc), item_id))
        return None
    if result < 0:
        errors.append(_error(entry, "INVALID_TIME", f"{item_id} 的 {field} 不能为负", item_id))
        return None
    return result
