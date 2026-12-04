"""Deterministic directed routing and alternative sorting-port selection."""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Mapping

from .model import Device, Edge, Node


@dataclass(frozen=True)
class Route:
    node_ids: tuple[str, ...]
    edge_ids: tuple[str, ...]
    total_time: Fraction

    @property
    def destination(self) -> str:
        return self.node_ids[-1]

    def to_dict(self) -> dict[str, object]:
        return {
            "node_ids": list(self.node_ids),
            "edge_ids": list(self.edge_ids),
            "total_time": self.total_time,
        }


def build_adjacency(edges: Mapping[str, Edge] | Iterable[Edge]) -> dict[str, list[tuple[Edge, str]]]:
    adjacency: dict[str, list[tuple[Edge, str]]] = {}
    edge_iter = edges.values() if isinstance(edges, Mapping) else edges
    for edge in edge_iter:
        adjacency.setdefault(edge.source, []).append((edge, edge.target))
    for outgoing in adjacency.values():
        outgoing.sort(key=lambda item: item[0].id)
    return adjacency


def has_path(edges: Mapping[str, Edge] | Iterable[Edge], start: str, goal: str) -> bool:
    if start == goal:
        return True
    adjacency = build_adjacency(edges)
    seen = {start}
    stack = [start]
    while stack:
        current = stack.pop()
        for _edge, target in adjacency.get(current, []):
            if target == goal:
                return True
            if target not in seen:
                seen.add(target)
                stack.append(target)
    return False


def find_shortest_path(
    edges: Mapping[str, Edge] | Iterable[Edge],
    start: str,
    goal: str,
    *,
    forbidden_nodes: set[str] | None = None,
) -> Route | None:
    """Find the shortest travel-time route.

    Equal-time routes are resolved by the lexicographically smallest edge-id
    sequence, making repeated runs byte-for-byte identical.
    """
    if start == goal:
        return Route((start,), (), Fraction(0))
    forbidden_nodes = forbidden_nodes or set()
    adjacency = build_adjacency(edges)
    # heap item: (total time, edge-id sequence, current node)
    heap: list[tuple[Fraction, tuple[str, ...], str]] = [(Fraction(0), (), start)]
    best: dict[str, tuple[Fraction, tuple[str, ...]]] = {start: (Fraction(0), ())}

    while heap:
        total, edge_sequence, current = heapq.heappop(heap)
        if best.get(current) != (total, edge_sequence):
            continue
        if current == goal:
            node_sequence = [start]
            # Recover nodes from edge endpoints using the ordered edge map.
            edge_by_id = edges if isinstance(edges, Mapping) else {edge.id: edge for edge in edges}
            for edge_id in edge_sequence:
                node_sequence.append(edge_by_id[edge_id].target)
            return Route(tuple(node_sequence), edge_sequence, total)
        for edge, target in adjacency.get(current, []):
            if target in forbidden_nodes and target != goal:
                continue
            candidate_total = total + edge.travel_time
            candidate_edges = edge_sequence + (edge.id,)
            candidate_key = (candidate_total, candidate_edges)
            old = best.get(target)
            if old is None or candidate_key < old:
                best[target] = candidate_key
                heapq.heappush(heap, (candidate_total, candidate_edges, target))
    return None


def select_alternative_sort(
    edges: Mapping[str, Edge],
    nodes: Mapping[str, Node],
    current_node: str,
    *,
    unavailable_device_ids: set[str] | None = None,
    exclude_device_ids: set[str] | None = None,
) -> tuple[Device, Route] | None:
    """Select the reachable active sorting port with the shortest route."""
    unavailable_device_ids = unavailable_device_ids or set()
    exclude_device_ids = exclude_device_ids or set()
    candidates: list[tuple[Fraction, int, str, Device, Route]] = []
    for node in nodes.values():
        device = node.device
        if device is None or node.id != device.node_id:
            continue
        if device.id in unavailable_device_ids or device.id in exclude_device_ids:
            continue
        route = find_shortest_path(edges, current_node, node.id)
        if route is None:
            continue
        # Primary key is travel time.  Device priority and node id are stable
        # tie-breakers when bypass travel times are equal.
        candidates.append((route.total_time, device.priority, node.id, device, route))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    _time, _priority, _node_id, device, route = candidates[0]
    return device, route
