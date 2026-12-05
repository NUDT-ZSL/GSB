"""Collapse cascade propagation and cause-chain reconstruction."""

from __future__ import annotations

from dataclasses import asdict
from collections import deque
from typing import Any

from .models import Edge, Scenario
from .physics import (
    component_reaches,
    edge_list,
    find_unsupported_components,
    incoming_component_edges,
    resolve_edge_weight,
)


def edge_view(scenario: Scenario, edge: Edge) -> dict[str, Any]:
    view = asdict(edge)
    view["resolved_allocation_weight"] = resolve_edge_weight(scenario, edge)
    return view


def _critical_edge(scenario: Scenario, component_id: str, interface_id: str | None, edges: list[Edge]) -> Edge | None:
    if interface_id:
        for edge in edges:
            if edge.source_component_id == component_id and edge.source_interface_id == interface_id:
                return edge
        for edge in edges:
            if (
                edge.source_component_id == component_id
                and edge.source_interface_id == interface_id
            ) or (
                edge.kind == "component_connection"
                and edge.target_component_id == component_id
                and edge.target_interface_id == interface_id
            ):
                return edge
    outgoing = [edge for edge in edges if edge.source_component_id == component_id]
    return outgoing[0] if outgoing else None


def _causal_cut_event(
    component_id: str,
    cut_events: list[dict[str, Any]],
    start_edges: dict[str, Edge] | list[Edge],
) -> dict[str, Any] | None:
    start_list = edge_list(start_edges)
    for event in cut_events:
        edge = event["edge"]
        if component_reaches(component_id, edge.source_component_id, start_list):
            return event
    return None


def _root_stage(cause: dict[str, Any]) -> dict[str, Any]:
    return {
        "stage": "ROOT_CAUSE",
        "component_id": cause["component_id"],
        "cause_type": cause["cause_type"],
        "edge_id": cause.get("edge_id"),
        "interface_id": cause.get("interface_id"),
        "detail": cause["detail"],
    }


def _propagation_stage(edge: Edge, parent_id: str, child_id: str) -> dict[str, Any]:
    return {
        "stage": "DEPENDENCY_PROPAGATION",
        "edge_id": edge.id,
        "from_component_id": parent_id,
        "to_component_id": child_id,
        "relation": edge.kind,
        "detail": f"构件 {parent_id} 失稳后，沿接口/支撑边 {edge.id} 解除对上层构件 {child_id} 的承托",
    }


def analyze_collapse(
    scenario: Scenario,
    active_ids: set[str] | list[str],
    edges: dict[str, Edge] | list[Edge],
    loads: dict[str, float],
    cut_events: list[dict[str, Any]],
    start_edges: dict[str, Edge] | list[Edge],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], list[tuple[str, str, str]]]:
    """Build overload list and ordered collapse sequence with attribution."""

    active = set(active_ids)
    current_edges = edge_list(edges)
    components = scenario.components

    overload_list: list[dict[str, Any]] = []
    for cid in sorted(active):
        spec = components[cid]
        force = float(loads.get(cid, spec.self_weight))
        ratio = force / spec.load_capacity
        if force > spec.load_capacity:
            critical_edge = _critical_edge(scenario, cid, spec.weak_interface_id, current_edges)
            critical_interface = spec.weak_interface_id or (
                critical_edge.source_interface_id if critical_edge is not None else None
            )
            overload_list.append(
                {
                    "component_id": cid,
                    "name": spec.name,
                    "level": spec.level,
                    "self_weight": spec.self_weight,
                    "load_capacity": spec.load_capacity,
                    "actual_force": force,
                    "load_ratio": ratio,
                    "utilization_percent": ratio * 100.0,
                    "overloaded": True,
                    "critical_interface_id": critical_interface,
                    "critical_edge_id": critical_edge.id if critical_edge is not None else None,
                    "cause_type": "INTERFACE_OVERLOAD",
                }
            )

    unsupported_ids = find_unsupported_components(active, current_edges)
    unsupported_list: list[dict[str, Any]] = []
    for cid in unsupported_ids:
        cut_event = _causal_cut_event(cid, cut_events, start_edges)
        cut_edge = cut_event["edge"] if cut_event else None
        spec = components[cid]
        force = float(loads.get(cid, spec.self_weight))
        unsupported_list.append(
            {
                "component_id": cid,
                "name": spec.name,
                "level": spec.level,
                "actual_force": force,
                "load_ratio": force / spec.load_capacity,
                "unsupported": True,
                "causal_cut_edge_id": cut_edge.id if cut_edge is not None else None,
                "cause_type": "SUPPORT_PATH_CUT",
                "detail": "当前装配图中不存在到达底座支撑点的承重路径",
            }
        )

    root_causes: dict[str, list[dict[str, Any]]] = {}
    root_edge_by_cause: dict[tuple[str, str], Edge | None] = {}
    overload_cause_by_id: dict[str, dict[str, Any]] = {}
    unsupported_cause_by_id: dict[str, dict[str, Any]] = {}

    for item in overload_list:
        cid = item["component_id"]
        cause = {
            "cause_type": "INTERFACE_OVERLOAD",
            "component_id": cid,
            "interface_id": item["critical_interface_id"],
            "edge_id": item["critical_edge_id"],
            "detail": (
                f"实际受力 {item['actual_force']:.6g} 大于承载上限 {item['load_capacity']:.6g}，"
                f"受力占比 {item['utilization_percent']:.2f}%"
            ),
        }
        overload_cause_by_id[cid] = cause
        root_causes.setdefault(cid, []).append(cause)
        root_edge_by_cause[(cid, "INTERFACE_OVERLOAD")] = (
            next((edge for edge in current_edges if edge.id == item["critical_edge_id"]), None)
            if item["critical_edge_id"]
            else None
        )

    for item in unsupported_list:
        cid = item["component_id"]
        cut_event = _causal_cut_event(cid, cut_events, start_edges)
        cut_edge = cut_event["edge"] if cut_event else None
        cause = {
            "cause_type": "SUPPORT_PATH_CUT",
            "component_id": cid,
            "interface_id": cut_edge.source_interface_id if cut_edge else None,
            "edge_id": cut_edge.id if cut_edge else None,
            "detail": (
                f"前序拆除指令切断边 {cut_edge.id if cut_edge else '未知'}，"
                f"构件 {cid} 失去通往底座的支撑路径"
                if cut_edge
                else f"构件 {cid} 失去通往底座的支撑路径"
            ),
        }
        unsupported_cause_by_id[cid] = cause

    # A cut event's direct source endpoint is the structural root.  Other
    # components that become unreachable are discovered by reverse BFS and
    # recorded as propagation steps, not as additional independent sources.
    for event in cut_events:
        cut_edge = event["edge"]
        root_id = cut_edge.source_component_id
        if root_id not in unsupported_cause_by_id:
            continue
        cause = unsupported_cause_by_id[root_id]
        if not any(existing["cause_type"] == "SUPPORT_PATH_CUT" for existing in root_causes.get(root_id, [])):
            root_causes.setdefault(root_id, []).append(cause)
        root_edge_by_cause[(root_id, "SUPPORT_PATH_CUT")] = cut_edge

    root_order = sorted(root_causes, key=lambda cid: (components[cid].level, cid))
    sequence: list[dict[str, Any]] = []
    collapsed: set[str] = set()
    edge_status_updates: list[tuple[str, str, str]] = []

    for root_id in root_order:
        causes = root_causes[root_id]
        primary_cause = next((cause for cause in causes if cause["cause_type"] == "SUPPORT_PATH_CUT"), causes[0])
        primary_type = primary_cause["cause_type"]
        root_edge = root_edge_by_cause.get((root_id, primary_type))
        root_chain = [_root_stage(cause) for cause in causes]

        if root_id in collapsed:
            for item in sequence:
                if item["component_id"] == root_id:
                    existing_types = set(item["attribution_types"])
                    for cause in causes:
                        if cause["cause_type"] not in existing_types:
                            item["attribution_types"].append(cause["cause_type"])
                            item["cause_chain"].append(_root_stage(cause))
                            existing_types.add(cause["cause_type"])
            continue

        root_spec = components[root_id]
        root_force = float(loads.get(root_id, root_spec.self_weight))
        root_ratio = root_force / root_spec.load_capacity
        root_item = {
            "order": len(sequence) + 1,
            "component_id": root_id,
            "name": root_spec.name,
            "level": root_spec.level,
            "trigger_component_id": root_id,
            "root_cause_type": primary_type,
            "attribution_types": [cause["cause_type"] for cause in causes],
            "propagation_edge_id": root_edge.id if root_edge else None,
            "propagation_edge": edge_view(scenario, root_edge) if root_edge else None,
            "edge_role": "ROOT_CUT_SUPPORT" if primary_type == "SUPPORT_PATH_CUT" else "ROOT_FAILURE_INTERFACE",
            "cause_chain": root_chain,
            "actual_force": root_force,
            "load_ratio": root_ratio,
            "utilization_percent": root_ratio * 100.0,
        }
        sequence.append(root_item)
        collapsed.add(root_id)
        if root_edge is not None and primary_type == "INTERFACE_OVERLOAD":
            edge_status_updates.append((root_edge.id, "broken_overload", "overload_root_interface"))

        queue: deque[tuple[str, list[dict[str, Any]]]] = deque([(root_id, root_chain)])
        while queue:
            parent_id, chain = queue.popleft()
            for edge in incoming_component_edges(parent_id, current_edges):
                child_id = edge.source_component_id
                if child_id not in active or child_id in collapsed:
                    continue
                child_chain = chain + [_propagation_stage(edge, parent_id, child_id)]
                attribution_types = [primary_type]
                extra_causes = []
                if child_id in overload_cause_by_id:
                    extra_causes.append(overload_cause_by_id[child_id])
                if child_id in unsupported_cause_by_id and child_id not in root_causes:
                    extra_causes.append(unsupported_cause_by_id[child_id])
                for extra_cause in extra_causes:
                    stage = _root_stage(extra_cause)
                    if stage not in child_chain:
                        child_chain.append(stage)
                    if extra_cause["cause_type"] not in attribution_types:
                        attribution_types.append(extra_cause["cause_type"])
                child_spec = components[child_id]
                child_force = float(loads.get(child_id, child_spec.self_weight))
                child_ratio = child_force / child_spec.load_capacity
                sequence.append(
                    {
                        "order": len(sequence) + 1,
                        "component_id": child_id,
                        "name": child_spec.name,
                        "level": child_spec.level,
                        "trigger_component_id": root_id,
                        "root_cause_type": primary_type,
                        "attribution_types": attribution_types,
                        "propagation_edge_id": edge.id,
                        "propagation_edge": edge_view(scenario, edge),
                        "edge_role": "DEPENDENCY_PROPAGATION",
                        "cause_chain": child_chain,
                        "actual_force": child_force,
                        "load_ratio": child_ratio,
                        "utilization_percent": child_ratio * 100.0,
                    }
                )
                collapsed.add(child_id)
                edge_status_updates.append((edge.id, "broken_by_collapse", f"propagate_from:{parent_id}"))
                queue.append((child_id, child_chain))

    propagation_edges: list[dict[str, Any]] = []
    seen_edge_ids: set[str] = set()
    for item in sequence:
        edge_view_data = item.get("propagation_edge")
        edge_id = item.get("propagation_edge_id")
        if edge_id and edge_id not in seen_edge_ids:
            seen_edge_ids.add(edge_id)
            propagation_edges.append(edge_view_data or {"id": edge_id})

    cause_summary: list[dict[str, Any]] = []
    for root_id in root_order:
        root_cause = root_causes[root_id][0]
        linked_items = [item for item in sequence if item["trigger_component_id"] == root_id]
        root_item = next((item for item in sequence if item["component_id"] == root_id), None)
        cause_summary.append(
            {
                "trigger_component_id": root_id,
                "level": components[root_id].level,
                "cause_types": [cause["cause_type"] for cause in root_causes[root_id]],
                "trigger_edge_id": root_cause.get("edge_id"),
                "sequence_order": root_item["order"] if root_item else None,
                "collapsed_sequence": [item["component_id"] for item in linked_items],
                "propagation_edge_ids": [item["propagation_edge_id"] for item in linked_items if item.get("propagation_edge_id")],
                "summary": "；".join(cause["detail"] for cause in root_causes[root_id]),
            }
        )

    collapse = {
        "occurred": bool(sequence),
        "source_count": len(root_order),
        "sources": [
            {
                "component_id": root_id,
                "level": components[root_id].level,
                "causes": root_causes[root_id],
            }
            for root_id in root_order
        ],
        "sequence": sequence,
        "collapsed_component_ids": [item["component_id"] for item in sequence],
        "propagation_edges": propagation_edges,
        "cause_summary": cause_summary,
    }
    return overload_list, unsupported_list, collapse, edge_status_updates
