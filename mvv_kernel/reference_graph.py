"""Independent graph-theory reference implementation.

This module intentionally does not import the primary cycle detector.  It recomputes
weak components with union-find and enumerates cycles by multigraph DFS rooted at
the lexicographically smallest transaction of every cycle.
"""

from __future__ import annotations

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


def weak_components(transactions: dict[str, Any], edges: Iterable[dict[str, Any]]) -> list[list[str]]:
    parent = {tx_id: tx_id for tx_id in transactions}

    def find(node: str) -> str:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root == right_root:
            return
        if left_root < right_root:
            parent[right_root] = left_root
        else:
            parent[left_root] = right_root

    for edge in edges:
        if edge["from_tx"] in parent and edge["to_tx"] in parent:
            union(edge["from_tx"], edge["to_tx"])
    grouped: dict[str, list[str]] = {}
    for tx_id in transactions:
        grouped.setdefault(find(tx_id), []).append(tx_id)
    components = sorted(
        (sorted(group) for group in grouped.values()),
        key=lambda group: (transactions[group[0]].timestamp, group),
    )
    return components


def _canonicalize(edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    positions = range(len(edges))
    start = min(positions, key=lambda position: (edges[position]["from_tx"], position))
    return edges[start:] + edges[:start]


def all_elementary_cycles(
    transactions: dict[str, Any],
    edges: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    node_ids = sorted(transactions)
    adjacency: dict[str, list[dict[str, Any]]] = {tx_id: [] for tx_id in node_ids}
    for edge in edges:
        if edge["from_tx"] != edge["to_tx"]:
            adjacency.setdefault(edge["from_tx"], []).append(edge)
    for source in adjacency:
        adjacency[source].sort(
            key=lambda edge: (
                edge["to_tx"],
                edge["dependency_type"],
                edge["object_key"],
                edge["from_op_index"],
                edge["to_op_index"],
                not edge["direct"],
                tuple(edge["intermediate_versions"]),
            )
        )

    found: dict[tuple[tuple[Any, ...], ...], list[dict[str, Any]]] = {}

    def dfs(start: str, current: str, path_edges: list[dict[str, Any]], visited: set[str]) -> None:
        for edge in adjacency.get(current, []):
            neighbour = edge["to_tx"]
            if neighbour == start:
                canonical = _canonicalize(path_edges + [edge])
                found.setdefault(tuple(_edge_identity(item) for item in canonical), canonical)
                continue
            if neighbour in visited or neighbour < start:
                continue
            visited.add(neighbour)
            path_edges.append(edge)
            dfs(start, neighbour, path_edges, visited)
            path_edges.pop()
            visited.remove(neighbour)

    for start in node_ids:
        dfs(start, start, [], {start})

    result: list[dict[str, Any]] = []
    for canonical in found.values():
        nodes = [edge["from_tx"] for edge in canonical]
        min_timestamp = min(transactions[node].timestamp for node in nodes)
        result.append(
            {
                "transactions": nodes,
                "transaction_sequence": nodes + [nodes[0]],
                "dependency_types": [edge["dependency_type"] for edge in canonical],
                "objects": [edge["object_key"] for edge in canonical],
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
                    for edge in canonical
                ],
                "signature": {
                    "transactions": nodes,
                    "dependency_types": [edge["dependency_type"] for edge in canonical],
                    "objects": [edge["object_key"] for edge in canonical],
                    "direct": [edge["direct"] for edge in canonical],
                },
            }
        )
    result.sort(
        key=lambda cycle: (
            cycle["min_timestamp"],
            cycle["transactions"],
            cycle["dependency_types"],
            cycle["objects"],
        )
    )
    return result
