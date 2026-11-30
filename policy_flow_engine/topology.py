"""Topology endpoint coverage and deterministic shortest-path computation."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .errors import ERROR_CODES, InputDataError
from .inputs import load_json
from .intervals import (
    Interval,
    interval_subtract_all,
    normalize_intervals,
    parse_ipv4_values,
    split_interval_by_breaks,
)


@dataclass(frozen=True)
class Endpoint:
    endpoint_id: str
    node: str
    networks: tuple[Interval, ...]

    def to_dict(self) -> dict:
        return {
            "endpoint_id": self.endpoint_id,
            "node": self.node,
            "network_count": len(self.networks),
        }


@dataclass
class Topology:
    nodes: list[str]
    adjacency: dict[str, list[str]]
    endpoints: list[Endpoint]

    @property
    def endpoint_networks(self) -> list[Interval]:
        return normalize_intervals(
            network for endpoint in self.endpoints for network in endpoint.networks
        )

    def missing_endpoint_coverage(self, intervals: Iterable[Interval]) -> list[Interval]:
        missing: list[Interval] = []
        endpoint_networks = self.endpoint_networks
        for interval in normalize_intervals(intervals):
            missing.extend(interval_subtract_all(interval, endpoint_networks))
        return missing

    def endpoints_covering(self, interval: Interval) -> list[Endpoint]:
        result = []
        for endpoint in self.endpoints:
            if any(
                max(interval.start, network.start) < min(interval.end, network.end)
                for network in endpoint.networks
            ):
                result.append(endpoint)
        return sorted(result, key=lambda endpoint: endpoint.endpoint_id)

    def endpoint_for_ip(self, ip_value: int) -> Endpoint | None:
        for endpoint in self.endpoints:
            if any(network.start <= ip_value < network.end for network in endpoint.networks):
                return endpoint
        return None

    def find_path(self, source: str, destination: str) -> list[str] | None:
        if source not in self.adjacency or destination not in self.adjacency:
            return None
        queue: deque[tuple[str, list[str]]] = deque([(source, [source])])
        seen = {source}
        while queue:
            node, path = queue.popleft()
            if node == destination:
                return path
            for neighbor in self.adjacency[node]:
                if neighbor not in seen:
                    seen.add(neighbor)
                    queue.append((neighbor, path + [neighbor]))
        return None

    def path_hops(self, path: list[str]) -> list[dict]:
        return [
            {"hop": index + 1, "node": node}
            for index, node in enumerate(path)
        ]

    def to_dict(self) -> dict:
        return {
            "node_count": len(self.nodes),
            "nodes": list(self.nodes),
            "links": [
                {"from": node, "to": neighbor}
                for node in self.nodes
                for neighbor in self.adjacency[node]
                if node < neighbor
            ],
            "endpoints": [endpoint.to_dict() for endpoint in self.endpoints],
        }


def _normalize_nodes(payload: object, errors: list[dict]) -> list[str]:
    raw_nodes = payload.get("nodes", []) if isinstance(payload, dict) else []
    nodes: list[str] = []
    if isinstance(raw_nodes, dict):
        raw_nodes = [{"id": key, **value} for key, value in raw_nodes.items()]
    if not isinstance(raw_nodes, list):
        errors.append(
            {
                "code": ERROR_CODES.TOPOLOGY_NODE_INVALID,
                "entry_id": "topology:nodes",
                "message": "nodes must be an array or object",
            }
        )
        return nodes
    for index, raw in enumerate(raw_nodes):
        if isinstance(raw, str):
            node_id = raw
        elif isinstance(raw, dict):
            node_id = raw.get("id", raw.get("node", raw.get("name")))
        else:
            node_id = None
        if not isinstance(node_id, str) or not node_id:
            errors.append(
                {
                    "code": ERROR_CODES.TOPOLOGY_NODE_INVALID,
                    "entry_id": f"topology:node:{index}",
                    "message": "node needs a non-empty id",
                }
            )
            continue
        if node_id not in nodes:
            nodes.append(node_id)
    return nodes


def _parse_endpoints(
    payload: object, nodes: list[str], errors: list[dict]
) -> list[Endpoint]:
    raw_endpoints = payload.get("endpoints", []) if isinstance(payload, dict) else []
    if isinstance(raw_endpoints, dict):
        raw_endpoints = [
            {"id": key, **value} for key, value in raw_endpoints.items()
        ]
    if not isinstance(raw_endpoints, list):
        errors.append(
            {
                "code": ERROR_CODES.TOPOLOGY_ENDPOINT_MISSING,
                "entry_id": "topology:endpoints",
                "message": "endpoints must be an array or object",
            }
        )
        return []
    endpoints: list[Endpoint] = []
    for index, raw in enumerate(raw_endpoints):
        entry_id = f"topology:endpoint:{index}"
        if not isinstance(raw, dict):
            errors.append(
                {
                    "code": ERROR_CODES.TOPOLOGY_ENDPOINT_MISSING,
                    "entry_id": entry_id,
                    "message": "endpoint must be an object",
                }
            )
            continue
        endpoint_id = str(raw.get("id", raw.get("endpoint_id", entry_id)))
        node = raw.get("node")
        if not isinstance(node, str) or not node:
            errors.append(
                {
                    "code": ERROR_CODES.TOPOLOGY_ENDPOINT_MISSING,
                    "entry_id": endpoint_id,
                    "field": "node",
                    "message": "endpoint node is required",
                }
            )
            continue
        if node not in nodes:
            errors.append(
                {
                    "code": ERROR_CODES.TOPOLOGY_ENDPOINT_MISSING,
                    "entry_id": endpoint_id,
                    "field": "node",
                    "message": f"endpoint refers to unknown topology node {node!r}",
                }
            )
            continue
        network_value = raw.get(
            "networks", raw.get("network", raw.get("cidrs", raw.get("cidr")))
        )
        if network_value is None:
            errors.append(
                {
                    "code": ERROR_CODES.TOPOLOGY_ENDPOINT_MISSING,
                    "entry_id": endpoint_id,
                    "field": "network",
                    "message": "endpoint network is required",
                }
            )
            continue
        try:
            networks = parse_ipv4_values(
                network_value, entry_id=endpoint_id, field="network"
            )
        except InputDataError as exc:
            errors.append(exc.to_dict())
            continue
        endpoints.append(Endpoint(endpoint_id, node, tuple(networks)))
    return sorted(endpoints, key=lambda endpoint: endpoint.endpoint_id)


def load_topology(path: Path) -> tuple[Topology, list[dict]]:
    payload = load_json(path, "topology")
    if not isinstance(payload, dict):
        raise InputDataError(
            ERROR_CODES.INPUT_FILE_INVALID, "topology", "topology must be an object"
        )
    errors: list[dict] = []
    nodes = _normalize_nodes(payload, errors)
    adjacency = {node: [] for node in nodes}
    raw_links = payload.get("links", [])
    if not isinstance(raw_links, list):
        errors.append(
            {
                "code": ERROR_CODES.TOPOLOGY_LINK_INVALID,
                "entry_id": "topology:links",
                "message": "links must be an array",
            }
        )
        raw_links = []
    for index, raw in enumerate(raw_links):
        if isinstance(raw, list) and len(raw) == 2:
            left, right = raw
        elif isinstance(raw, dict):
            left = raw.get("from", raw.get("source", raw.get("a")))
            right = raw.get("to", raw.get("target", raw.get("b")))
        else:
            left = right = None
        if left not in adjacency or right not in adjacency or left == right:
            errors.append(
                {
                    "code": ERROR_CODES.TOPOLOGY_LINK_INVALID,
                    "entry_id": f"topology:link:{index}",
                    "message": f"invalid or unknown link endpoints: {left!r}, {right!r}",
                }
            )
            continue
        adjacency[left].append(right)
        adjacency[right].append(left)
    for node in adjacency:
        adjacency[node] = sorted(set(adjacency[node]))
    endpoints = _parse_endpoints(payload, nodes, errors)
    return Topology(sorted(nodes), adjacency, endpoints), errors


def endpoint_boundaries(topology: Topology) -> list[int]:
    breaks = {0, 2**32}
    for network in topology.endpoint_networks:
        breaks.add(network.start)
        breaks.add(network.end)
    return sorted(breaks)


def split_by_endpoints(interval: Interval, topology: Topology) -> list[Interval]:
    return split_interval_by_breaks(interval, endpoint_boundaries(topology))

