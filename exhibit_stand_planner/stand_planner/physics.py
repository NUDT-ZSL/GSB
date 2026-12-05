"""Deterministic load allocation and support-graph traversal."""

from __future__ import annotations

from collections import deque
from typing import Iterable

from .models import Edge, Scenario

LOAD_COMPARE_REL_TOL = 1e-9
LOAD_COMPARE_ABS_TOL = 1e-12


def resolve_edge_weight(scenario: Scenario, edge: Edge) -> float:
    """Resolve an edge share weight.

    An explicit edge weight wins.  Otherwise the supporting endpoint's
    component/support ``allocation_weight`` is used, giving a component-level
    share parameter a concrete meaning in multi-path load splits.
    """
    if edge.allocation_weight is not None:
        return float(edge.allocation_weight)
    if edge.kind == "support_contact" and edge.target_support_id in scenario.supports:
        return float(scenario.supports[edge.target_support_id].allocation_weight)
    if edge.kind == "component_connection" and edge.target_component_id in scenario.components:
        return float(scenario.components[edge.target_component_id].allocation_weight)
    return 1.0


def edge_list(edges: Iterable[Edge] | dict[str, Edge]) -> list[Edge]:
    if isinstance(edges, dict):
        return list(edges.values())
    return list(edges)


def compute_loads(
    scenario: Scenario,
    active_component_ids: Iterable[str],
    edges: Iterable[Edge] | dict[str, Edge],
    target_component_ids: Iterable[str] | None = None,
) -> dict[str, float]:
    """Allocate self weights and incoming loads top-down.

    For every source component its total force is split among all outgoing
    support edges using normalized resolved share weights.  A component with
    several support paths therefore receives summed transfers without counting
    the same source load more than once.
    """
    active = set(active_component_ids)
    all_edges = edge_list(edges)
    if target_component_ids is None:
        compute_set = set(active)
    else:
        compute_set = set(target_component_ids) & active

    loads: dict[str, float] = {
        cid: float(scenario.components[cid].self_weight)
        for cid in compute_set
        if cid in scenario.components
    }
    ordered = sorted(
        compute_set,
        key=lambda cid: (-scenario.components[cid].level, cid),
    )

    for source_id in ordered:
        outgoing = [edge for edge in all_edges if edge.source_component_id == source_id]
        if not outgoing:
            continue
        weights = [max(0.0, resolve_edge_weight(scenario, edge)) for edge in outgoing]
        total_weight = sum(weights)
        if total_weight <= 0.0:
            continue
        source_force = loads.get(source_id, scenario.components[source_id].self_weight)
        for edge, weight in zip(outgoing, weights):
            transferred = source_force * weight / total_weight
            if edge.kind == "component_connection" and edge.target_component_id in loads:
                target_id = edge.target_component_id
                loads[target_id] = loads.get(target_id, 0.0) + transferred
    return loads


def outgoing_edges(component_id: str, edges: Iterable[Edge]) -> list[Edge]:
    return [edge for edge in edge_list(edges) if edge.source_component_id == component_id]


def incoming_component_edges(component_id: str, edges: Iterable[Edge]) -> list[Edge]:
    return [
        edge
        for edge in edge_list(edges)
        if edge.kind == "component_connection" and edge.target_component_id == component_id
    ]


def has_base_path(start_id: str, edges: Iterable[Edge]) -> bool:
    """Return whether a component can follow directed load edges to a base."""
    all_edges = edge_list(edges)
    stack = [start_id]
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        for edge in outgoing_edges(current, all_edges):
            if edge.kind == "support_contact":
                return True
            if edge.kind == "component_connection" and edge.target_component_id:
                stack.append(edge.target_component_id)
    return False


def find_unsupported_components(active_ids: Iterable[str], edges: Iterable[Edge]) -> list[str]:
    active = set(active_ids)
    return sorted(cid for cid in active if not has_base_path(cid, edges))


def transitive_dependents(target_id: str, active_ids: Iterable[str], edges: Iterable[Edge]) -> set[str]:
    """Return active upper components whose load path reaches ``target_id``."""
    active = set(active_ids)
    all_edges = edge_list(edges)
    seen: set[str] = set()
    queue = deque([target_id])
    while queue:
        current = queue.popleft()
        for edge in incoming_component_edges(current, all_edges):
            upper_id = edge.source_component_id
            if upper_id in active and upper_id not in seen and upper_id != target_id:
                seen.add(upper_id)
                queue.append(upper_id)
    return seen


def undirected_component_closure(start_ids: Iterable[str], edges: Iterable[Edge]) -> set[str]:
    """Connected component closure using component-to-component support edges.

    Support contacts terminate at a base sink and therefore do not connect two
    catalogue components through the same JSON edge list.
    """
    all_edges = edge_list(edges)
    adjacency: dict[str, set[str]] = {}
    for edge in all_edges:
        if edge.kind != "component_connection":
            continue
        left = edge.source_component_id
        right = edge.target_component_id
        if not right:
            continue
        adjacency.setdefault(left, set()).add(right)
        adjacency.setdefault(right, set()).add(left)

    closure: set[str] = set()
    queue = deque()
    for start in start_ids:
        if start and start not in closure:
            closure.add(start)
            queue.append(start)
    while queue:
        current = queue.popleft()
        for neighbor in adjacency.get(current, ()):  # type: ignore[arg-type]
            if neighbor not in closure:
                closure.add(neighbor)
                queue.append(neighbor)
    return closure


def component_reaches(start_id: str, target_id: str, edges: Iterable[Edge]) -> bool:
    if start_id == target_id:
        return True
    all_edges = edge_list(edges)
    stack = [start_id]
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        for edge in outgoing_edges(current, all_edges):
            next_id = edge.target_component_id
            if next_id == target_id:
                return True
            if next_id and edge.kind == "component_connection" and next_id not in seen:
                stack.append(next_id)
    return False


def loads_match(incremental: dict[str, float], full: dict[str, float], component_ids: Iterable[str]) -> dict:
    rows = []
    max_abs_diff = 0.0
    matched = True
    for cid in sorted(component_ids):
        left = float(incremental.get(cid, full.get(cid, 0.0)))
        right = float(full.get(cid, incremental.get(cid, 0.0)))
        diff = abs(left - right)
        max_abs_diff = max(max_abs_diff, diff)
        within = diff <= LOAD_COMPARE_ABS_TOL + LOAD_COMPARE_REL_TOL * max(1.0, abs(left), abs(right))
        matched = matched and within
        rows.append(
            {
                "component_id": cid,
                "incremental_force": left,
                "full_force": right,
                "abs_diff": diff,
                "within_tolerance": within,
            }
        )
    return {
        "matched": matched,
        "relative_tolerance": LOAD_COMPARE_REL_TOL,
        "absolute_tolerance": LOAD_COMPARE_ABS_TOL,
        "max_abs_diff": max_abs_diff,
        "compared_component_count": len(rows),
        "per_component": rows,
    }
