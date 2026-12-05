"""Validation and normalization for the four planner input documents."""

from __future__ import annotations

import math
from typing import Any

from .errors import SchemaValidationError
from .models import ComponentSpec, Edge, InterfaceSpec, Scenario, SupportSpec


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _add_error(
    errors: list[dict[str, Any]],
    *,
    field_path: str,
    message: str,
    component_id: str | None = None,
    interface_id: str | None = None,
) -> None:
    errors.append(
        {
            "code": "E_SCHEMA",
            "component_id": component_id,
            "interface_id": interface_id,
            "field_path": field_path,
            "message": message,
        }
    )


def _as_list(doc: Any, preferred_key: str, alternate_key: str, path: str, errors: list[dict]) -> list[Any]:
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict):
        for key in (preferred_key, alternate_key):
            value = doc.get(key)
            if isinstance(value, list):
                return value
        _add_error(errors, field_path=f"{path}.{preferred_key}", message=f"字段必须是数组，实际为 {type(doc.get(preferred_key)).__name__}")
    else:
        _add_error(errors, field_path=path, message="输入文档必须是 JSON 对象或数组")
    return []


def _nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _pick(raw: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    return None


def _validate_positive_weight(raw: dict[str, Any], path: str, errors: list[dict], cid: str | None = None) -> float | None:
    if "allocation_weight" not in raw or raw["allocation_weight"] is None:
        return 1.0
    value = raw["allocation_weight"]
    if not _is_number(value) or float(value) <= 0:
        _add_error(
            errors,
            field_path=f"{path}.allocation_weight",
            message="分摊权重必须是大于 0 的有限数值",
            component_id=cid,
        )
        return None
    return float(value)


def _normalize_op(raw: dict[str, Any]) -> str | None:
    op = raw.get("op") or raw.get("type")
    if not _nonempty_string(op):
        return None
    op_text = str(op).strip().lower()
    if op_text in {"add", "add_component", "build", "assemble"}:
        return "add"
    if op_text in {"cut_edge", "remove_edge", "remove_connection", "cut_support", "remove_support_contact"}:
        return "cut_edge"
    if op_text in {"remove", "remove_component", "dismantle", "disassemble"}:
        if raw.get("target_type") == "edge" or (raw.get("edge_id") and not raw.get("component_id")):
            return "cut_edge"
        return "remove"
    return None


def validate_scenario(
    component_doc: dict[str, Any],
    support_doc: dict[str, Any],
    assembly_doc: dict[str, Any],
    command_doc: dict[str, Any],
) -> Scenario:
    """Validate all documents and return an executable :class:`Scenario`."""

    errors: list[dict[str, Any]] = []
    interface_owners: dict[str, dict[str, str]] = {}
    components: dict[str, ComponentSpec] = {}
    supports: dict[str, SupportSpec] = {}

    component_rows = _as_list(component_doc, "components", "component_list", "$.components", errors)
    for index, raw in enumerate(component_rows):
        path = f"components[{index}]"
        if not isinstance(raw, dict):
            _add_error(errors, field_path=path, message="构件条目必须是对象")
            continue
        cid = raw.get("id")
        if not _nonempty_string(cid):
            _add_error(errors, field_path=f"{path}.id", message="构件标识 id 必须是非空字符串")
            cid = f"<invalid-component-{index}>"
        elif cid in components:
            _add_error(errors, field_path=f"{path}.id", message=f"构件标识重复: {cid}", component_id=cid)

        weight = raw.get("self_weight")
        if not _is_number(weight) or float(weight) < 0:
            _add_error(errors, field_path=f"{path}.self_weight", message="自重必须是大于等于 0 的有限数值", component_id=cid)

        capacity = raw.get("load_capacity")
        if not _is_number(capacity) or float(capacity) <= 0:
            _add_error(
                errors,
                field_path=f"{path}.load_capacity",
                message="承载上限 load_capacity 必须是大于 0 的有限数值",
                component_id=cid,
            )

        level = raw.get("level")
        if not isinstance(level, int) or isinstance(level, bool) or level < 1:
            _add_error(errors, field_path=f"{path}.level", message="所属层级 level 必须是大于等于 1 的整数", component_id=cid)

        interface_type = raw.get("interface_type")
        if not _nonempty_string(interface_type):
            _add_error(errors, field_path=f"{path}.interface_type", message="接口类型 interface_type 必须是非空字符串", component_id=cid)

        allocation_weight = _validate_positive_weight(raw, path, errors, cid)

        interfaces: list[InterfaceSpec] = []
        raw_interfaces = raw.get("interfaces")
        if raw_interfaces is None:
            interface_id = raw.get("interface_id", f"{cid}/INTERFACE")
            if not _nonempty_string(interface_id):
                _add_error(errors, field_path=f"{path}.interface_id", message="构件接口标识必须是非空字符串", component_id=cid)
                interface_id = f"{cid}/INVALID_INTERFACE"
            if interface_id in interface_owners:
                _add_error(
                    errors,
                    field_path=f"{path}.interface_id",
                    message=f"接口标识全局重复: {interface_id}",
                    component_id=cid,
                    interface_id=interface_id,
                )
            interface_owners[interface_id] = {
                "owner_kind": "component",
                "owner_id": cid,
                "interface_type": str(interface_type or ""),
            }
            interfaces.append(InterfaceSpec(interface_id, str(interface_type or ""), "primary"))
        elif isinstance(raw_interfaces, list):
            for interface_index, interface_raw in enumerate(raw_interfaces):
                interface_path = f"{path}.interfaces[{interface_index}]"
                if not isinstance(interface_raw, dict):
                    _add_error(errors, field_path=interface_path, message="接口条目必须是对象", component_id=cid)
                    continue
                interface_id = interface_raw.get("id")
                if not _nonempty_string(interface_id):
                    _add_error(errors, field_path=f"{interface_path}.id", message="接口标识 id 必须是非空字符串", component_id=cid)
                    continue
                if interface_id in interface_owners:
                    _add_error(
                        errors,
                        field_path=f"{interface_path}.id",
                        message=f"接口标识全局重复: {interface_id}",
                        component_id=cid,
                        interface_id=interface_id,
                    )
                interface_type_value = interface_raw.get("interface_type", interface_type)
                if not _nonempty_string(interface_type_value):
                    _add_error(
                        errors,
                        field_path=f"{interface_path}.interface_type",
                        message="接口类型必须是非空字符串",
                        component_id=cid,
                        interface_id=interface_id,
                    )
                interface_owners[interface_id] = {
                    "owner_kind": "component",
                    "owner_id": cid,
                    "interface_type": str(interface_type_value or ""),
                }
                interfaces.append(
                    InterfaceSpec(
                        interface_id,
                        str(interface_type_value or ""),
                        str(interface_raw.get("role", "interface")),
                    )
                )
        else:
            _add_error(errors, field_path=f"{path}.interfaces", message="interfaces 必须是数组", component_id=cid)

        weak_interface_id = raw.get("weak_interface_id")
        if weak_interface_id is not None and weak_interface_id not in {item.id for item in interfaces}:
            _add_error(
                errors,
                field_path=f"{path}.weak_interface_id",
                message="weak_interface_id 必须引用该构件声明的接口标识",
                component_id=cid,
                interface_id=str(weak_interface_id),
            )

        if _nonempty_string(cid) and cid not in components and not any(e["component_id"] == cid and "重复" in e["message"] for e in errors):
            components[cid] = ComponentSpec(
                id=cid,
                name=str(raw.get("name", cid)),
                self_weight=float(weight) if _is_number(weight) else 0.0,
                load_capacity=float(capacity) if _is_number(capacity) and float(capacity) > 0 else 1.0,
                interface_type=str(interface_type or ""),
                level=int(level) if isinstance(level, int) and not isinstance(level, bool) and level >= 1 else 1,
                allocation_weight=allocation_weight or 1.0,
                interfaces=tuple(interfaces),
                weak_interface_id=str(weak_interface_id) if weak_interface_id else None,
            )

    support_rows = _as_list(support_doc, "supports", "base_supports", "$.base_supports", errors)
    for index, raw in enumerate(support_rows):
        path = f"base_supports[{index}]"
        if not isinstance(raw, dict):
            _add_error(errors, field_path=path, message="底座支撑点条目必须是对象")
            continue
        sid = raw.get("id")
        if not _nonempty_string(sid):
            _add_error(errors, field_path=f"{path}.id", message="支撑点标识 id 必须是非空字符串")
            sid = f"<invalid-support-{index}>"
        elif sid in supports:
            _add_error(errors, field_path=f"{path}.id", message=f"底座支撑点标识重复: {sid}", interface_id=None)
        interface_type = raw.get("interface_type")
        if not _nonempty_string(interface_type):
            _add_error(errors, field_path=f"{path}.interface_type", message="支撑接口类型必须是非空字符串", interface_id=raw.get("interface_id"))
        interface_id = raw.get("interface_id", f"{sid}/BASE_INTERFACE")
        if not _nonempty_string(interface_id):
            _add_error(errors, field_path=f"{path}.interface_id", message="底座接口标识必须是非空字符串", component_id=None)
            interface_id = f"{sid}/INVALID_BASE_INTERFACE"
        if interface_id in interface_owners:
            _add_error(
                errors,
                field_path=f"{path}.interface_id",
                message=f"接口标识全局重复: {interface_id}",
                interface_id=interface_id,
            )
        interface_owners[interface_id] = {
            "owner_kind": "support",
            "owner_id": sid,
            "interface_type": str(interface_type or ""),
        }
        allocation_weight = _validate_positive_weight(raw, path, errors)
        if _nonempty_string(sid) and sid not in supports:
            supports[sid] = SupportSpec(
                id=sid,
                interface_id=interface_id,
                interface_type=str(interface_type or ""),
                label=str(raw.get("label", sid)),
                allocation_weight=allocation_weight or 1.0,
            )

    edges: list[Edge] = []
    edge_ids: set[str] = set()

    def register_edge_id(edge_id: Any, path: str) -> str | None:
        if not _nonempty_string(edge_id):
            _add_error(errors, field_path=f"{path}.id", message="连接/接触边标识 id 必须是非空字符串")
            return None
        if edge_id in edge_ids:
            _add_error(errors, field_path=f"{path}.id", message=f"边标识重复: {edge_id}", interface_id=None)
        edge_ids.add(str(edge_id))
        return str(edge_id)

    def check_interface_reference(interface_id: Any, expected_owner_kind: str, expected_owner_id: str, path: str) -> str | None:
        if not _nonempty_string(interface_id):
            _add_error(errors, field_path=path, message="接口标识必须是非空字符串", component_id=expected_owner_id)
            return None
        owner = interface_owners.get(str(interface_id))
        if owner is None:
            _add_error(
                errors,
                field_path=path,
                message=f"引用了未在构件清单或底座支撑点中声明的接口: {interface_id}",
                component_id=expected_owner_id if expected_owner_kind == "component" else None,
                interface_id=str(interface_id),
            )
            return str(interface_id)
        if owner["owner_kind"] != expected_owner_kind or owner["owner_id"] != expected_owner_id:
            _add_error(
                errors,
                field_path=path,
                message=f"接口 {interface_id} 不属于 {expected_owner_kind}:{expected_owner_id}（实际属于 {owner['owner_kind']}:{owner['owner_id']}）",
                component_id=expected_owner_id if expected_owner_kind == "component" else None,
                interface_id=str(interface_id),
            )
        return str(interface_id)

    def check_type_match(edge_type: Any, first_id: str | None, second_id: str | None, path: str, cid: str | None) -> str:
        first_type = interface_owners.get(first_id or "", {}).get("interface_type", "")
        second_type = interface_owners.get(second_id or "", {}).get("interface_type", "")
        if edge_type is not None and not _nonempty_string(edge_type):
            _add_error(errors, field_path=f"{path}.interface_type", message="边的 interface_type 必须是非空字符串", component_id=cid)
        elif edge_type is not None and (str(edge_type) != first_type or str(edge_type) != second_type):
            _add_error(
                errors,
                field_path=f"{path}.interface_type",
                message=f"接口类型不匹配: 边声明 {edge_type!r}，端点为 {first_type!r} 与 {second_type!r}",
                component_id=cid,
                interface_id=first_id or second_id,
            )
        elif first_type and second_type and first_type != second_type:
            _add_error(
                errors,
                field_path=f"{path}.interface_type",
                message=f"两端接口类型不匹配: {first_id}={first_type!r}, {second_id}={second_type!r}",
                component_id=cid,
                interface_id=first_id or second_id,
            )
        return str(edge_type or first_type or second_type or "")

    connection_rows = _as_list(assembly_doc, "connections", "component_connections", "$.assembly.connections", errors)
    for index, raw in enumerate(connection_rows):
        path = f"assembly.connections[{index}]"
        if not isinstance(raw, dict):
            _add_error(errors, field_path=path, message="构件连接条目必须是对象")
            continue
        edge_id = register_edge_id(_pick(raw, ("id", "edge_id")), path)
        upper_id = _pick(raw, ("upper_component_id", "from_component_id", "source_component_id"))
        upper_if = _pick(raw, ("upper_interface_id", "from_interface_id", "source_interface_id"))
        lower_id = _pick(raw, ("lower_component_id", "to_component_id", "target_component_id"))
        lower_if = _pick(raw, ("lower_interface_id", "to_interface_id", "target_interface_id"))
        if not _nonempty_string(upper_id) or upper_id not in components:
            _add_error(errors, field_path=f"{path}.upper_component_id", message=f"上方构件标识不存在: {upper_id}", component_id=str(upper_id) if upper_id else None)
        if not _nonempty_string(lower_id) or lower_id not in components:
            _add_error(errors, field_path=f"{path}.lower_component_id", message=f"下方构件标识不存在: {lower_id}", component_id=str(lower_id) if lower_id else None)
        upper_if_id = check_interface_reference(upper_if, "component", str(upper_id), f"{path}.upper_interface_id") if _nonempty_string(upper_id) else None
        lower_if_id = check_interface_reference(lower_if, "component", str(lower_id), f"{path}.lower_interface_id") if _nonempty_string(lower_id) else None
        edge_type = check_type_match(raw.get("interface_type"), upper_if_id, lower_if_id, path, str(upper_id) if upper_id else None)
        weight = _validate_positive_weight(raw, path, errors, str(upper_id) if upper_id else None)
        if _nonempty_string(upper_id) and _nonempty_string(lower_id) and upper_id in components and lower_id in components:
            if upper_id == lower_id:
                _add_error(errors, field_path=f"{path}.upper_component_id", message="构件不能与自身建立承重连接", component_id=str(upper_id))
            if components[str(upper_id)].level <= components[str(lower_id)].level:
                _add_error(
                    errors,
                    field_path=f"{path}.level",
                    message=(
                        "承重连接必须从高层构件指向低层构件: "
                        f"{upper_id}(level={components[str(upper_id)].level}) -> {lower_id}(level={components[str(lower_id)].level})"
                    ),
                    component_id=str(upper_id),
                    interface_id=upper_if_id,
                )
        if edge_id is not None and not errors:
            edges.append(
                Edge(
                    id=edge_id,
                    kind="component_connection",
                    interface_type=edge_type,
                    source_component_id=str(upper_id),
                    source_interface_id=str(upper_if_id or ""),
                    target_component_id=str(lower_id),
                    target_interface_id=str(lower_if_id or ""),
                    allocation_weight=weight,
                )
            )

    contact_rows = _as_list(assembly_doc, "support_contacts", "supportContacts", "$.assembly.support_contacts", errors)
    for index, raw in enumerate(contact_rows):
        path = f"assembly.support_contacts[{index}]"
        if not isinstance(raw, dict):
            _add_error(errors, field_path=path, message="支撑接触条目必须是对象")
            continue
        edge_id = register_edge_id(_pick(raw, ("id", "edge_id")), path)
        support_id = _pick(raw, ("support_id", "base_support_id"))
        component_id = _pick(raw, ("component_id",))
        component_if = _pick(raw, ("component_interface_id", "interface_id"))
        base_if = _pick(raw, ("base_interface_id", "support_interface_id"))
        if not _nonempty_string(support_id) or support_id not in supports:
            _add_error(errors, field_path=f"{path}.support_id", message=f"底座支撑点不存在: {support_id}", interface_id=base_if)
        if not _nonempty_string(component_id) or component_id not in components:
            _add_error(errors, field_path=f"{path}.component_id", message=f"构件标识不存在: {component_id}", component_id=str(component_id) if component_id else None)
        component_if_id = check_interface_reference(component_if, "component", str(component_id), f"{path}.component_interface_id") if _nonempty_string(component_id) else None
        if _nonempty_string(support_id) and support_id in supports and not _nonempty_string(base_if):
            base_if = supports[str(support_id)].interface_id
        base_if_id = check_interface_reference(base_if, "support", str(support_id), f"{path}.base_interface_id") if _nonempty_string(support_id) else None
        edge_type = check_type_match(raw.get("interface_type"), component_if_id, base_if_id, path, str(component_id) if component_id else None)
        weight = _validate_positive_weight(raw, path, errors, str(component_id) if component_id else None)
        if edge_id is not None:
            edges.append(
                Edge(
                    id=edge_id,
                    kind="support_contact",
                    interface_type=edge_type,
                    source_component_id=str(component_id or ""),
                    source_interface_id=str(component_if_id or ""),
                    target_support_id=str(support_id or ""),
                    target_interface_id=str(base_if_id or base_if or ""),
                    allocation_weight=weight,
                )
            )

    # Directed-cycle and base-reachability checks for the initial graph.
    graph: dict[str, list[str]] = {}
    outgoing_edges: dict[str, list[Edge]] = {cid: [] for cid in components}
    endpoint_components: set[str] = set()
    for edge in edges:
        if edge.source_component_id in components:
            outgoing_edges.setdefault(edge.source_component_id, []).append(edge)
            endpoint_components.add(edge.source_component_id)
        if edge.kind == "component_connection" and edge.target_component_id in components:
            graph.setdefault(edge.source_component_id, []).append(edge.target_component_id)
            endpoint_components.add(edge.target_component_id)

    color: dict[str, int] = {cid: 0 for cid in components}
    cycle_nodes: list[str] = []

    def dfs_cycle(node: str) -> bool:
        color[node] = 1
        for neighbor in graph.get(node, []):
            if color.get(neighbor, 0) == 1:
                cycle_nodes.append(neighbor)
                return True
            if color.get(neighbor, 0) == 0 and dfs_cycle(neighbor):
                return True
        color[node] = 2
        return False

    for cid in sorted(graph):
        if color[cid] == 0 and dfs_cycle(cid):
            _add_error(
                errors,
                field_path="assembly.connections",
                message=f"承重连接图存在有环路径，涉及构件: {', '.join(cycle_nodes) or cid}",
                component_id=cycle_nodes[0] if cycle_nodes else cid,
            )
            break

    explicit_active = assembly_doc.get("active_component_ids") if isinstance(assembly_doc, dict) else None
    if explicit_active is None:
        initial_active_ids = sorted(endpoint_components)
    elif isinstance(explicit_active, list):
        initial_active_ids = []
        for value in explicit_active:
            if not _nonempty_string(value) or value not in components:
                _add_error(errors, field_path="assembly.active_component_ids", message=f"初始活动构件不存在: {value}")
            else:
                initial_active_ids.append(str(value))
        initial_active_ids = sorted(set(initial_active_ids) | endpoint_components)
    else:
        _add_error(errors, field_path="assembly.active_component_ids", message="active_component_ids 必须是数组")
        initial_active_ids = sorted(endpoint_components)

    def reaches_base(start: str) -> bool:
        stack = [start]
        seen: set[str] = set()
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            for edge in outgoing_edges.get(current, []):
                if edge.kind == "support_contact":
                    return True
                target = edge.target_component_id
                if target and target in components and target not in seen:
                    stack.append(target)
        return False

    for cid in initial_active_ids:
        if cid in components and not reaches_base(cid):
            _add_error(
                errors,
                field_path="assembly.support_contacts",
                message=f"初始活动构件 {cid} 没有经接口/支撑接触到达底座支撑点的可用路径",
                component_id=cid,
            )

    normalized_turns = _validate_commands(command_doc, components, supports, edge_ids, errors)

    if errors:
        raise SchemaValidationError(errors)

    seed = None
    for doc in (component_doc, support_doc, assembly_doc, command_doc):
        if isinstance(doc, dict) and isinstance(doc.get("seed"), int) and not isinstance(doc.get("seed"), bool):
            seed = int(doc["seed"])
            break
    return Scenario(
        components=components,
        supports=supports,
        edges=edges,
        turns=normalized_turns,
        initial_active_ids=initial_active_ids,
        seed=seed,
        source_docs={
            "components": component_doc,
            "base_supports": support_doc,
            "initial_assembly": assembly_doc,
            "commands": command_doc,
        },
    )


def _validate_commands(
    command_doc: Any,
    components: dict[str, ComponentSpec],
    supports: dict[str, SupportSpec],
    initial_edge_ids: set[str],
    errors: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not isinstance(command_doc, dict) or not isinstance(command_doc.get("turns"), list):
        _add_error(errors, field_path="commands.turns", message="指令文档必须包含 turns 数组")
        return []

    normalized_turns: list[dict[str, Any]] = []
    command_edge_ids: set[str] = set()
    for turn_index, turn_raw in enumerate(command_doc["turns"]):
        turn_path = f"commands.turns[{turn_index}]"
        if not isinstance(turn_raw, dict):
            _add_error(errors, field_path=turn_path, message="回合条目必须是对象")
            continue
        instructions_raw = turn_raw.get("instructions", turn_raw.get("commands"))
        if not isinstance(instructions_raw, list):
            _add_error(errors, field_path=f"{turn_path}.instructions", message="回合必须包含 instructions 数组")
            continue
        normalized_instructions: list[dict[str, Any]] = []
        for instruction_index, raw in enumerate(instructions_raw):
            instruction_path = f"{turn_path}.instructions[{instruction_index}]"
            if not isinstance(raw, dict):
                _add_error(errors, field_path=instruction_path, message="指令必须是对象")
                continue
            seq = raw.get("seq", instruction_index + 1)
            if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
                _add_error(errors, field_path=f"{instruction_path}.seq", message="逻辑序号 seq 必须是大于等于 1 的整数")
                seq = instruction_index + 1
            op = _normalize_op(raw)
            if op is None:
                _add_error(errors, field_path=f"{instruction_path}.op", message=f"不支持的指令类型: {raw.get('op')!r}")
                continue
            normalized: dict[str, Any] = {"seq": seq, "op": op, "raw": raw}

            if op == "add":
                cid = raw.get("component_id") or raw.get("target_component_id")
                if not _nonempty_string(cid) or cid not in components:
                    _add_error(
                        errors,
                        field_path=f"{instruction_path}.component_id",
                        message=f"加建构件不存在于构件清单: {cid}",
                        component_id=str(cid) if cid else None,
                    )
                attachments_raw = raw.get("attachments")
                if attachments_raw is None and isinstance(raw.get("attachment"), dict):
                    attachments_raw = [raw["attachment"]]
                elif attachments_raw is None and any(key in raw for key in ("attachment_type", "lower_component_id", "support_id")):
                    attachments_raw = [raw]
                if not isinstance(attachments_raw, list) or not attachments_raw:
                    _add_error(errors, field_path=f"{instruction_path}.attachments", message="加建指令必须提供一个或多个 attachment/attachments")
                    continue
                attachments: list[dict[str, Any]] = []
                for attachment_index, attachment_raw in enumerate(attachments_raw):
                    attachment_path = f"{instruction_path}.attachments[{attachment_index}]"
                    if not isinstance(attachment_raw, dict):
                        _add_error(errors, field_path=attachment_path, message="attachment 必须是对象")
                        continue
                    attachment_type = attachment_raw.get("attachment_type") or attachment_raw.get("type")
                    if attachment_type not in ("connection", "support"):
                        attachment_type = "support" if attachment_raw.get("support_id") else "connection"
                    own_interface = attachment_raw.get("component_interface_id") or attachment_raw.get("interface_id")
                    if own_interface is not None and _nonempty_string(cid) and cid in components:
                        if components[cid].interface(str(own_interface)) is None:
                            _add_error(
                                errors,
                                field_path=f"{attachment_path}.component_interface_id",
                                message="加建构件未声明该接口标识",
                                component_id=str(cid),
                                interface_id=str(own_interface),
                            )
                    edge_id = attachment_raw.get("edge_id") or attachment_raw.get("id")
                    if edge_id is not None:
                        if not _nonempty_string(edge_id):
                            _add_error(errors, field_path=f"{attachment_path}.edge_id", message="边标识必须是非空字符串")
                        elif edge_id in initial_edge_ids or edge_id in command_edge_ids:
                            _add_error(errors, field_path=f"{attachment_path}.edge_id", message=f"指令边标识与初始边或其他指令边重复: {edge_id}")
                        else:
                            command_edge_ids.add(str(edge_id))
                    weight = attachment_raw.get("allocation_weight")
                    if weight is not None and (not _is_number(weight) or float(weight) <= 0):
                        _add_error(errors, field_path=f"{attachment_path}.allocation_weight", message="分摊权重必须是大于 0 的有限数值")
                    normalized_attachment: dict[str, Any] = {
                        "attachment_type": attachment_type,
                        "component_interface_id": own_interface,
                        "interface_type": attachment_raw.get("interface_type"),
                        "allocation_weight": float(weight) if _is_number(weight) else None,
                        "edge_id": str(edge_id) if _nonempty_string(edge_id) else None,
                    }
                    if attachment_type == "connection":
                        anchor_id = attachment_raw.get("lower_component_id") or attachment_raw.get("anchor_component_id") or attachment_raw.get("target_component_id")
                        anchor_interface = attachment_raw.get("lower_interface_id") or attachment_raw.get("anchor_interface_id") or attachment_raw.get("target_interface_id")
                        if not _nonempty_string(anchor_id) or anchor_id not in components:
                            _add_error(errors, field_path=f"{attachment_path}.lower_component_id", message=f"连接锚定构件不存在: {anchor_id}", component_id=str(cid) if cid else None)
                        elif anchor_interface is not None and components[str(anchor_id)].interface(str(anchor_interface)) is None:
                            _add_error(
                                errors,
                                field_path=f"{attachment_path}.lower_interface_id",
                                message="锚定构件未声明该接口标识",
                                component_id=str(anchor_id),
                                interface_id=str(anchor_interface),
                            )
                        normalized_attachment["lower_component_id"] = str(anchor_id) if _nonempty_string(anchor_id) else None
                        normalized_attachment["lower_interface_id"] = str(anchor_interface) if _nonempty_string(anchor_interface) else None
                    else:
                        support_id = attachment_raw.get("support_id") or attachment_raw.get("base_support_id")
                        base_interface = attachment_raw.get("base_interface_id") or attachment_raw.get("support_interface_id")
                        if not _nonempty_string(support_id) or support_id not in supports:
                            _add_error(errors, field_path=f"{attachment_path}.support_id", message=f"底座支撑点不存在: {support_id}", component_id=str(cid) if cid else None)
                        elif base_interface is not None and base_interface != supports[str(support_id)].interface_id:
                            _add_error(
                                errors,
                                field_path=f"{attachment_path}.base_interface_id",
                                message="底座接口标识与支撑点声明不一致",
                                interface_id=str(base_interface),
                            )
                        normalized_attachment["support_id"] = str(support_id) if _nonempty_string(support_id) else None
                        normalized_attachment["base_interface_id"] = str(base_interface) if _nonempty_string(base_interface) else None
                    attachments.append(normalized_attachment)
                normalized["component_id"] = str(cid) if _nonempty_string(cid) else None
                normalized["attachments"] = attachments
            elif op == "remove":
                cid = raw.get("component_id") or raw.get("target_component_id")
                if not _nonempty_string(cid) or cid not in components:
                    _add_error(
                        errors,
                        field_path=f"{instruction_path}.component_id",
                        message=f"拆除构件不存在于构件清单: {cid}",
                        component_id=str(cid) if cid else None,
                    )
                normalized["component_id"] = str(cid) if _nonempty_string(cid) else None
            else:
                edge_id = raw.get("edge_id") or raw.get("target_edge_id")
                if not _nonempty_string(edge_id):
                    _add_error(errors, field_path=f"{instruction_path}.edge_id", message="cut_edge 指令必须提供 edge_id")
                normalized["edge_id"] = str(edge_id) if _nonempty_string(edge_id) else None

            normalized_instructions.append(normalized)
        normalized_turns.append({"turn": turn_raw.get("turn", turn_index + 1), "instructions": normalized_instructions})
    return normalized_turns
