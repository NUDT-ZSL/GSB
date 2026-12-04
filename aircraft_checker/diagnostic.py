"""Human-readable text diagnostic rendering."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from .model import AssemblyModel


def _component_label(model: AssemblyModel, component_id: str) -> str:
    component = model.components[component_id]
    return f"{component_id}({component.name})"


def _support_marker(result: Mapping[str, Any]) -> str:
    if result["closed"]:
        return "[支撑闭合]"
    break_info = result["break"] or {}
    disconnected_at = (
        f"{break_info.get('component_id')}->{break_info.get('parent_id')}"
        if break_info.get("parent_id") is not None
        else str(break_info.get("component_id"))
    )
    return (
        f"[悬空 断点={disconnected_at} "
        f"原因={break_info.get('reason', 'UNKNOWN')}]"
    )


def _reachability_marker(item: Mapping[str, Any]) -> str:
    if item["status"] == "removed":
        return f"[已拆除 step={item.get('removal_step')}]"
    if item["status"] == "blocked":
        blocking = item.get("blocking_source") or {}
        return (
            f"[不可达 阻断={blocking.get('component_id')} "
            f"step={blocking.get('removal_step')}]"
        )
    return "[可达]"


def _chain_text(result: Mapping[str, Any]) -> str:
    pieces: List[str] = []
    for entry in result["chain"]:
        component_id = entry["component_id"]
        if entry.get("terminal"):
            pieces.append(f"{component_id}[ROOT]")
            continue
        contact = entry.get("contact_id") or "NO-CONTACT"
        faces = entry.get("contact_faces")
        face_text = (
            f"{faces['child']}/{faces['parent']}" if faces else "-/-"
        )
        if entry["edge_valid"]:
            pieces.append(f"{component_id} =[{contact} {face_text}]=> {entry['parent_id']}")
        else:
            pieces.append(
                f"{component_id} =[{contact} {face_text} XX {entry.get('edge_reason')}]=> {entry['parent_id']}"
            )
    return " ; ".join(pieces) if pieces else "(无支撑链)"


def render_diagnostic(
    model: AssemblyModel,
    analysis: Mapping[str, Any],
) -> str:
    support_by_component = analysis["support"]["by_component"]
    reach_by_component = analysis["reachability"]["by_component"]
    conflicts = analysis["connectivity"]["conflicts"]

    conflict_marks: Dict[str, List[str]] = {}
    for conflict in conflicts:
        part_a, part_b = conflict["component_pair"]
        fastener_text = ",".join(conflict["fastener_ids"])
        conflict_marks.setdefault(part_a, []).append(
            f"冲突紧固件={fastener_text}<->{part_b}"
        )
        conflict_marks.setdefault(part_b, []).append(
            f"冲突紧固件={fastener_text}<->{part_a}"
        )

    lines: List[str] = []
    lines.append("航空装配检修文本诊断视图")
    lines.append(f"种子={model.seed} 根舱段={model.root_id}")
    lines.append("图例: [支撑闭合]/[悬空], [可达]/[不可达]/[已拆除], [冲突紧固件]")
    lines.append("")

    def render_node(
        component_id: str,
        prefix: str,
        is_last: bool,
        is_root: bool,
    ) -> None:
        if is_root:
            branch = ""
        else:
            branch = "+-- " if is_last else "|-- "
        markers = [
            _support_marker(support_by_component[component_id]),
            _reachability_marker(reach_by_component[component_id]),
        ]
        markers.extend(f"[{item}]" for item in conflict_marks.get(component_id, []))
        lines.append(
            f"{prefix}{branch}{_component_label(model, component_id)} "
            + " ".join(markers)
        )
        children = model.children.get(component_id, ())
        for index, child_id in enumerate(children):
            child_is_last = index == len(children) - 1
            child_prefix = prefix if is_root else prefix + ("    " if is_last else "|   ")
            render_node(child_id, child_prefix, child_is_last, False)

    render_node(model.root_id, "", True, True)

    lines.append("")
    lines.append("支撑链明细")
    for component_id in sorted(support_by_component):
        result = support_by_component[component_id]
        status = "闭合" if result["closed"] else "断开"
        lines.append(f"- {component_id} [{status}] {_chain_text(result)}")

    lines.append("")
    lines.append("悬空清单与断开位置")
    dangling = analysis["support"]["dangling"]
    if not dangling:
        lines.append("- 无")
    for item in dangling:
        lines.append(
            f"- {item['component_id']}: 断开于 {item['disconnected_at']} "
            f"原因={item['reason']} 接触记录={item['support_contact_id'] or '-'} "
            f"建议={item['action_hint']}"
        )

    lines.append("")
    lines.append("连通冲突与紧固件反向归因")
    if not conflicts:
        lines.append("- 无")
    for conflict in conflicts:
        part_a, part_b = conflict["component_pair"]
        lines.append(
            f"- 冲突部件对 {part_a} <-> {part_b} "
            f"原因={conflict['reason_code']} 紧固件={','.join(conflict['fastener_ids'])}"
        )
        for fastener in conflict["fasteners"]:
            lines.append(
                f"  {fastener['id']}: {fastener['part_a']}({fastener['face_a']}) "
                f"<-> {fastener['part_b']}({fastener['face_b']}) note={fastener['note']}"
            )

    lines.append("")
    lines.append("检修可达性与阻断中间件")
    blocked = analysis["reachability"]["blocked_components"]
    if not blocked:
        lines.append("- 无阻断")
    for item in blocked:
        lines.append(
            f"- {item['component_id']} 不可达: 阻断中间件={item['blocking_component_id']} "
            f"拆除步骤={item['removal_step']} 路径={' > '.join(item['access_path'])}"
        )

    blockers: Dict[str, int] = {}
    for item in blocked:
        blockers[item["blocking_component_id"]] = (
            blockers.get(item["blocking_component_id"], 0) + 1
        )
    lines.append(
        "- 阻断中间件汇总: "
        + (
            ", ".join(f"{key}({value}项)" for key, value in sorted(blockers.items()))
            if blockers
            else "无"
        )
    )

    lines.append("")
    lines.append("按拆装顺序已移除部件")
    removed = analysis["reachability"]["removed_components"]
    if not removed:
        lines.append("- 无")
    for item in removed:
        lines.append(
            f"- step={item['removal_step']} {item['component_id']}"
        )
    return "\n".join(lines) + "\n"
