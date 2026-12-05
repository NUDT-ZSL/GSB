from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from typing import Any

from .model import LayerSpec


@dataclass
class TopologyResult:
    order: list[str]
    position: dict[str, int]
    predecessors: dict[str, list[str]]
    dependents: dict[str, list[str]]
    dangling: list[dict[str, str]] = field(default_factory=list)
    cycles: list[list[str]] = field(default_factory=list)
    cycle_layers: list[str] = field(default_factory=list)
    valid: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "order": self.order,
            "position": self.position,
            "dangling": self.dangling,
            "cycles": self.cycles,
            "cycle_layers": self.cycle_layers,
            "valid": self.valid,
        }


def _strongly_connected_components(
    node_ids: list[str], adjacency: dict[str, list[str]]
) -> list[list[str]]:
    visited: set[str] = set()
    finish_order: list[str] = []

    for start in node_ids:
        if start in visited:
            continue
        visited.add(start)
        stack: list[tuple[str, int]] = [(start, 0)]
        while stack:
            node, edge_index = stack[-1]
            neighbors = adjacency.get(node, [])
            if edge_index < len(neighbors):
                nxt = neighbors[edge_index]
                stack[-1] = (node, edge_index + 1)
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append((nxt, 0))
            else:
                finish_order.append(node)
                stack.pop()

    reverse: dict[str, list[str]] = {node: [] for node in node_ids}
    for node in node_ids:
        for nxt in adjacency.get(node, []):
            reverse.setdefault(nxt, []).append(node)

    components: list[list[str]] = []
    assigned: set[str] = set()
    for start in reversed(finish_order):
        if start in assigned:
            continue
        component: list[str] = []
        stack = [start]
        assigned.add(start)
        while stack:
            node = stack.pop()
            component.append(node)
            for nxt in reverse.get(node, []):
                if nxt not in assigned:
                    assigned.add(nxt)
                    stack.append(nxt)
        components.append(component)
    return components


def _extract_cycle(
    component: list[str], adjacency: dict[str, list[str]]
) -> list[str] | None:
    members = set(component)
    start = sorted(component)[0]
    stack: list[str] = [start]
    path: list[str] = []
    position_in_path: dict[str, int] = {}
    visited: set[str] = set()

    def dfs(node: str) -> list[str] | None:
        visited.add(node)
        position_in_path[node] = len(path)
        path.append(node)
        for nxt in adjacency.get(node, []):
            if nxt not in members:
                continue
            if nxt in position_in_path:
                cycle = path[position_in_path[nxt] :]
                return cycle
            if nxt not in visited:
                cycle = dfs(nxt)
                if cycle is not None:
                    return cycle
        path.pop()
        position_in_path.pop(node, None)
        return None

    return dfs(start)


def build_topology(layers: list[LayerSpec] | tuple[LayerSpec, ...]) -> TopologyResult:
    specs = list(layers)
    index_by_id = {layer.layer_id: layer.manifest_index for layer in specs}
    node_ids = [layer.layer_id for layer in specs]
    id_set = set(node_ids)

    predecessors: dict[str, list[str]] = {layer_id: [] for layer_id in node_ids}
    dependents: dict[str, list[str]] = {layer_id: [] for layer_id in node_ids}
    dangling: list[dict[str, str]] = []
    indegree: dict[str, int] = {layer_id: 0 for layer_id in node_ids}

    for layer in specs:
        unique_deps = list(dict.fromkeys(layer.depends_on))
        for dependency in unique_deps:
            if dependency not in id_set:
                dangling.append(
                    {
                        "layer_id": layer.layer_id,
                        "missing_dependency": dependency,
                    }
                )
                continue
            predecessors[layer.layer_id].append(dependency)
            dependents[dependency].append(layer.layer_id)
            indegree[layer.layer_id] += 1

    heap: list[tuple[int, str]] = [
        (index_by_id[layer_id], layer_id)
        for layer_id in node_ids
        if indegree[layer_id] == 0
    ]
    heapq.heapify(heap)
    order: list[str] = []
    while heap:
        _, layer_id = heapq.heappop(heap)
        order.append(layer_id)
        for dependent in dependents[layer_id]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                heapq.heappush(heap, (index_by_id[dependent], dependent))

    cycles: list[list[str]] = []
    cycle_layers: set[str] = set()
    if len(order) != len(node_ids):
        for component in _strongly_connected_components(node_ids, dependents):
            is_self_loop = len(component) == 1 and component[0] in dependents.get(component[0], [])
            if len(component) > 1 or is_self_loop:
                ordered_component = sorted(component, key=lambda item: index_by_id[item])
                cycle_layers.update(ordered_component)
                cycle = _extract_cycle(component, dependents)
                if cycle:
                    cycles.append(cycle)
                else:
                    cycles.append(ordered_component)

    position = {layer_id: index + 1 for index, layer_id in enumerate(order)}
    valid = not dangling and not cycles
    return TopologyResult(
        order=order,
        position=position,
        predecessors=predecessors,
        dependents=dependents,
        dangling=dangling,
        cycles=cycles,
        cycle_layers=sorted(cycle_layers, key=lambda item: index_by_id[item]),
        valid=valid,
    )


def transitive_dependents(layer_id: str, dependents: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    stack = list(dependents.get(layer_id, []))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(dependents.get(current, []))
    return seen


def transitive_dependencies(layer_id: str, predecessors: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    stack = list(predecessors.get(layer_id, []))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(predecessors.get(current, []))
    return seen
