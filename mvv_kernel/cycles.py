"""Primary elementary-cycle detector.

The primary implementation deliberately uses Johnson's vertex-cycle algorithm,
then expands every parallel dependency edge for each vertex transition.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import product
from typing import Any, Iterable


def _edge_identity(edge: dict[str, Any]) -> tuple[Any, ...]:
    return (
        edge["from_tx"],
        edge["to_tx"],
        edge["dependency_type"],
        edge["object_key"],
        edge["from_op_index"],
        edge["to_op_index"],
        edge["direct"],
        tuple(edge["intermediate_versions"]),
    )


def _edge_sort_key(edge: dict[str, Any]) -> tuple[Any, ...]:
    return (
        edge["to_tx"],
        edge["dependency_type"],
        edge["object_key"],
        edge["from_op_index"],
        edge["to_op_index"],
        not edge["direct"],
        tuple(edge["intermediate_versions"]),
        edge.get("edge_id", ""),
    )


def _tarjan_scc(nodes: list[str], adjacency: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []

    def visit(node: str) -> None:
        nonlocal index
        indices[node] = index
        lowlinks[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for neighbour in adjacency[node]:
            if neighbour not in indices:
                visit(neighbour)
                lowlinks[node] = min(lowlinks[node], lowlinks[neighbour])
            elif neighbour in on_stack:
                lowlinks[node] = min(lowlinks[node], indices[neighbour])
        if lowlinks[node] == indices[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            components.append(sorted(component))

    for node in nodes:
        if node not in indices:
            visit(node)
    return components


def _johnson_vertex_cycles(nodes: list[str], node_arcs: dict[str, set[str]]) -> list[list[str]]:
    """Return all elementary vertex cycles exactly once using Johnson's strategy."""

    cycles: list[list[str]] = []
    order_index = {node: position for position, node in enumerate(nodes)}

    for start_position, start in enumerate(nodes):
        allowed = set(nodes[start_position:])
        restricted_adjacency = {
            node: {neighbour for neighbour in node_arcs.get(node, set()) if neighbour in allowed}
            for node in allowed
        }
        components = _tarjan_scc(sorted(allowed, key=lambda item: order_index[item]), restricted_adjacency)
        component = next((component for component in components if start in component), None)
        if component is None or len(component) < 2:
            continue
        component_set = set(component)
        if any(node not in component_set for node in {start}):
            continue

        adjacency = {
            node: sorted(
                (neighbour for neighbour in restricted_adjacency[node] if neighbour in component_set),
                key=lambda item: order_index[item],
            )
            for node in component
        }
        blocked = {node: False for node in component}
        blocked_by: dict[str, set[str]] = {node: set() for node in component}
        path_stack: list[str] = []

        def unblock(node: str) -> None:
            blocked[node] = False
            for dependent in list(blocked_by[node]):
                blocked_by[node].remove(dependent)
                if blocked[dependent]:
                    unblock(dependent)

        def circuit(node: str) -> bool:
            found = False
            path_stack.append(node)
            blocked[node] = True
            for neighbour in adjacency[node]:
                if neighbour == start:
                    cycles.append(list(path_stack))
                    found = True
                elif not blocked[neighbour]:
                    if circuit(neighbour):
                        found = True
            if found:
                unblock(node)
            else:
                for neighbour in adjacency[node]:
                    blocked_by[neighbour].add(node)
            path_stack.pop()
            return found

        circuit(start)

    return cycles


def _canonical_edge_cycle(edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    starts = [edge["from_tx"] for edge in edges]
    minimum_position = min(range(len(edges)), key=lambda position: (starts[position], position))
    return edges[minimum_position:] + edges[:minimum_position]


def _cycle_dict(
    edges: list[dict[str, Any]],
    transactions: dict[str, Any],
) -> dict[str, Any]:
    canonical_edges = _canonical_edge_cycle(edges)
    node_sequence = [edge["from_tx"] for edge in canonical_edges]
    min_timestamp = min(transactions[node].timestamp for node in node_sequence)
    return {
        "transactions": node_sequence,
        "transaction_sequence": node_sequence + [node_sequence[0]],
        "dependency_types": [edge["dependency_type"] for edge in canonical_edges],
        "objects": [edge["object_key"] for edge in canonical_edges],
        "min_timestamp": min_timestamp,
        "edges": [
            {
                "edge_id": edge.get("edge_id"),
                "from_tx": edge["from_tx"],
                "to_tx": edge["to_tx"],
                "dependency_type": edge["dependency_type"],
                "dependency_label": edge["dependency_label"],
                "object_key": edge["object_key"],
                "from_op_index": edge["from_op_index"],
                "to_op_index": edge["to_op_index"],
                "direct": edge["direct"],
                "indirect": edge["indirect"],
                "intermediate_versions": list(edge["intermediate_versions"]),
                "from_operation": edge["from_operation"],
                "to_operation": edge["to_operation"],
                "explanation": edge["explanation"],
            }
            for edge in canonical_edges
        ],
        "sort_key": (
            min_timestamp,
            tuple(node_sequence),
            tuple(edge["dependency_type"] for edge in canonical_edges),
            tuple(edge["object_key"] for edge in canonical_edges),
        ),
        "signature": {
            "transactions": node_sequence,
            "dependency_types": [edge["dependency_type"] for edge in canonical_edges],
            "objects": [edge["object_key"] for edge in canonical_edges],
            "direct": [edge["direct"] for edge in canonical_edges],
        },
    }


def enumerate_cycles(
    transactions: dict[str, Any],
    edges: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Enumerate all distinct elementary dependency cycles in deterministic order."""

    nodes = sorted(transactions)
    edge_adjacency: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    node_arcs: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        if edge["from_tx"] == edge["to_tx"]:
            continue
        edge_adjacency[edge["from_tx"]][edge["to_tx"]].append(edge)
        node_arcs[edge["from_tx"]].add(edge["to_tx"])
    for source in edge_adjacency:
        for target in edge_adjacency[source]:
            edge_adjacency[source][target].sort(key=_edge_sort_key)

    vertex_cycles = _johnson_vertex_cycles(nodes, node_arcs)
    seen: set[tuple[tuple[Any, ...], ...]] = set()
    result: list[dict[str, Any]] = []
    for vertex_cycle in vertex_cycles:
        transitions = [
            (vertex_cycle[index], vertex_cycle[(index + 1) % len(vertex_cycle)])
            for index in range(len(vertex_cycle))
        ]
        candidates = [edge_adjacency[source][target] for source, target in transitions]
        for variant in product(*candidates):
            canonical = _canonical_edge_cycle(list(variant))
            identity = tuple(_edge_identity(edge) for edge in canonical)
            if identity in seen:
                continue
            seen.add(identity)
            result.append(_cycle_dict(canonical, transactions))

    result.sort(key=lambda cycle: cycle["sort_key"])
    for index, cycle in enumerate(result, start=1):
        cycle["cycle_id"] = f"C{index:04d}"
    return result


def weakly_connected_components(transactions: dict[str, Any], edges: Iterable[dict[str, Any]]) -> list[list[str]]:
    adjacency: dict[str, set[str]] = {tx_id: set() for tx_id in transactions}
    for edge in edges:
        adjacency.setdefault(edge["from_tx"], set()).add(edge["to_tx"])
        adjacency.setdefault(edge["to_tx"], set()).add(edge["from_tx"])
    seen: set[str] = set()
    components: list[list[str]] = []
    for start in sorted(transactions, key=lambda tx_id: (transactions[tx_id].timestamp, tx_id)):
        if start in seen:
            continue
        stack = [start]
        seen.add(start)
        component: list[str] = []
        while stack:
            node = stack.pop()
            component.append(node)
            for neighbour in sorted(adjacency.get(node, set()), reverse=True):
                if neighbour not in seen:
                    seen.add(neighbour)
                    stack.append(neighbour)
        components.append(sorted(component))
    return sorted(components, key=lambda component: (transactions[component[0]].timestamp, component))
