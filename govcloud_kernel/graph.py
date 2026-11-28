"""Shard graph validation, stable topological sorting, and dependency closures."""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from typing import Any, Iterable

from .errors import validation_error
from .models import GraphEdge, Project
from .util import edge_id


@dataclass(frozen=True)
class ShardGraph:
    project: Project
    topological_order: tuple[str, ...]
    successors: dict[str, tuple[str, ...]]
    predecessors: dict[str, tuple[str, ...]]
    edges: tuple[GraphEdge, ...]
    edges_by_source: dict[str, tuple[GraphEdge, ...]]
    edges_by_target: dict[str, tuple[GraphEdge, ...]]
    edges_by_id: dict[str, GraphEdge]

    def service_order(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {service.service_id: [] for service in self.project.services}
        for shard_id in self.topological_order:
            service_id = self.project.shards_by_id[shard_id].service_id
            result[service_id].append(shard_id)
        return result

    def closure(self, seeds: Iterable[str], *, bidirectional: bool = True) -> list[str]:
        seed_set = {seed for seed in seeds if seed in self.project.shards_by_id}
        if not seed_set:
            return []
        if not bidirectional:
            return self._forward_closure(seed_set)
        seen = set(seed_set)
        queue = list(sorted(seed_set))
        while queue:
            current = queue.pop(0)
            neighbours = set(self.successors.get(current, ()))
            neighbours.update(self.predecessors.get(current, ()))
            for neighbour in sorted(neighbours):
                if neighbour not in seen:
                    seen.add(neighbour)
                    queue.append(neighbour)
        order_index = {shard_id: index for index, shard_id in enumerate(self.topological_order)}
        return sorted(seen, key=lambda item: (order_index.get(item, 10**9), item))

    def _forward_closure(self, seed_set: set[str]) -> list[str]:
        seen = set(seed_set)
        queue = list(sorted(seed_set))
        while queue:
            current = queue.pop(0)
            for successor in sorted(self.successors.get(current, ())):
                if successor not in seen:
                    seen.add(successor)
                    queue.append(successor)
        order_index = {shard_id: index for index, shard_id in enumerate(self.topological_order)}
        return sorted(seen, key=lambda item: (order_index.get(item, 10**9), item))

    def incident_edge_ids(self, shard_ids: Iterable[str]) -> list[str]:
        selected = set(shard_ids)
        edge_ids = {
            edge.edge_id
            for edge in self.edges
            if edge.source_shard in selected or edge.target_shard in selected
        }
        return sorted(edge_ids)

    def to_parse_dict(self) -> dict[str, Any]:
        service_order = self.service_order()
        shard_entries: list[dict[str, Any]] = []
        for position, shard_id in enumerate(self.topological_order, start=1):
            shard = self.project.shards_by_id[shard_id]
            successors = self.successors.get(shard_id, ())
            shard_entries.append(
                {
                    "shard_id": shard_id,
                    "service_id": shard.service_id,
                    "request_id": self.project.services_by_id[shard.service_id].request_id,
                    "predecessors": list(shard.predecessors),
                    "successors": list(successors),
                    "topological_position": position,
                    "resource_requirements": {
                        "param_bytes": shard.param_bytes,
                        "memory_bytes": shard.param_bytes,
                        "compute": shard.compute,
                        "input_shape": list(shard.input_shape),
                        "output_shape": list(shard.output_shape),
                        "dtype_bytes": shard.dtype_bytes,
                        "input_tensor_bytes": shard.input_tensor_bytes,
                        "output_tensor_bytes": shard.output_tensor_bytes,
                        "compatible_device_types": list(shard.compatible_device_types),
                    },
                    "graph_basis": (
                        f"validated {len(shard.predecessors)} predecessor(s); "
                        f"stable topological position {position}"
                    ),
                }
            )
        edge_entries = [
            {
                "edge_id": edge.edge_id,
                "source_shard": edge.source_shard,
                "target_shard": edge.target_shard,
                "service_id": edge.service_id,
                "request_id": edge.request_id,
                "tensor_shape": list(edge.tensor_shape),
                "dtype_bytes": edge.dtype_bytes,
                "tensor_bytes": edge.tensor_bytes,
            }
            for edge in self.edges
        ]
        services = [
            {
                "service_id": service.service_id,
                "display_name": service.display_name,
                "request_id": service.request_id,
                "rack_affinity": service.rack_affinity,
                "topological_order": service_order[service.service_id],
            }
            for service in self.project.services
        ]
        requests = [
            {
                "request_id": request.request_id,
                "service_ids": list(request.service_ids),
                "arrival_ms": request.arrival_ms,
                "deadline_ms": request.deadline_ms,
            }
            for request in self.project.requests
        ]
        rationale = [
            {
                "shard_id": shard_id,
                "decision": "topological_order",
                "basis": (
                    "all predecessors precede this shard; deterministic Kahn order "
                    "uses (service_id, shard_id) as tie-break"
                ),
            }
            for shard_id in self.topological_order
        ]
        return {
            "project_id": self.project.project_id,
            "topological_order": list(self.topological_order),
            "services": services,
            "requests": requests,
            "shards": shard_entries,
            "edges": edge_entries,
            "validation_summary": {
                "valid": True,
                "shard_count": len(self.project.shards),
                "edge_count": len(self.edges),
                "service_count": len(self.project.services),
                "request_count": len(self.project.requests),
                "cycle_free": True,
                "all_predecessors_present": True,
                "types_validated": True,
            },
            "rationale_summary": rationale,
        }


def _find_cycle(
    nodes: set[str], successors: dict[str, tuple[str, ...]]
) -> list[str]:
    """Return one deterministic cycle from the Kahn remainder."""
    color: dict[str, int] = {node: 0 for node in nodes}
    stack: list[str] = []
    stack_index: dict[str, int] = {}

    def visit(node: str) -> list[str] | None:
        color[node] = 1
        stack_index[node] = len(stack)
        stack.append(node)
        for successor in sorted(successors.get(node, ())):
            if successor not in nodes:
                continue
            if color[successor] == 0:
                found = visit(successor)
                if found:
                    return found
            elif color[successor] == 1:
                start = stack_index[successor]
                return stack[start:] + [successor]
        stack.pop()
        stack_index.pop(node, None)
        color[node] = 2
        return None

    for node in sorted(nodes):
        if color[node] == 0:
            found = visit(node)
            if found:
                return found
    return sorted(nodes)


def build_graph(project: Project) -> ShardGraph:
    shard_ids = set(project.shards_by_id)
    successors: dict[str, list[str]] = {shard_id: [] for shard_id in shard_ids}
    predecessors: dict[str, list[str]] = {}
    indegree: dict[str, int] = {}
    for shard in project.shards:
        missing = [predecessor for predecessor in shard.predecessors if predecessor not in shard_ids]
        if missing:
            raise validation_error(
                "GRAPH_PREDECESSOR_MISSING",
                f"shard {shard.shard_id} references missing predecessor(s)",
                shard_id=shard.shard_id,
                path=f"shards.{shard.shard_id}.predecessors",
                details={"missing_predecessors": missing},
            )
        predecessors[shard.shard_id] = sorted(shard.predecessors)
        indegree[shard.shard_id] = len(shard.predecessors)
        for predecessor in shard.predecessors:
            successors[predecessor].append(shard.shard_id)
    for shard_id in successors:
        successors[shard_id] = sorted(successors[shard_id])

    heap: list[tuple[str, str]] = []
    for shard_id, degree in indegree.items():
        if degree == 0:
            service_id = project.shards_by_id[shard_id].service_id
            heapq.heappush(heap, (service_id, shard_id))
    topological_order: list[str] = []
    while heap:
        _, shard_id = heapq.heappop(heap)
        topological_order.append(shard_id)
        for successor in successors[shard_id]:
            indegree[successor] -= 1
            if indegree[successor] == 0:
                service_id = project.shards_by_id[successor].service_id
                heapq.heappush(heap, (service_id, successor))
    if len(topological_order) != len(project.shards):
        remaining = {shard_id for shard_id, degree in indegree.items() if degree > 0}
        cycle = _find_cycle(remaining, {key: tuple(value) for key, value in successors.items()})
        first = cycle[0] if cycle else sorted(remaining)[0]
        raise validation_error(
            "GRAPH_CYCLE",
            f"shard dependency graph contains a cycle involving {first}",
            shard_id=first,
            path=f"shards.{first}.predecessors",
            details={"cycle": cycle},
        )

    edges: list[GraphEdge] = []
    for target_id in topological_order:
        target = project.shards_by_id[target_id]
        service = project.services_by_id[target.service_id]
        for source_id in predecessors[target_id]:
            source = project.shards_by_id[source_id]
            edges.append(
                GraphEdge(
                    edge_id=edge_id(source_id, target_id),
                    source_shard=source_id,
                    target_shard=target_id,
                    service_id=target.service_id,
                    request_id=service.request_id,
                    tensor_shape=source.output_shape,
                    dtype_bytes=source.dtype_bytes,
                    tensor_bytes=source.output_tensor_bytes,
                )
            )
    edges_by_source_lists: dict[str, list[GraphEdge]] = {shard_id: [] for shard_id in shard_ids}
    edges_by_target_lists: dict[str, list[GraphEdge]] = {shard_id: [] for shard_id in shard_ids}
    for edge in edges:
        edges_by_source_lists[edge.source_shard].append(edge)
        edges_by_target_lists[edge.target_shard].append(edge)
    edges_by_source = {
        key: tuple(sorted(value, key=lambda item: item.edge_id))
        for key, value in edges_by_source_lists.items()
    }
    edges_by_target = {
        key: tuple(sorted(value, key=lambda item: item.edge_id))
        for key, value in edges_by_target_lists.items()
    }
    return ShardGraph(
        project=project,
        topological_order=tuple(topological_order),
        successors={key: tuple(value) for key, value in successors.items()},
        predecessors={key: tuple(value) for key, value in predecessors.items()},
        edges=tuple(edges),
        edges_by_source=edges_by_source,
        edges_by_target=edges_by_target,
        edges_by_id={edge.edge_id: edge for edge in edges},
    )


def parse_project_graph(project: Project) -> ShardGraph:
    return build_graph(project)
