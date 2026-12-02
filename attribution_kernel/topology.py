"""Topology loading, strict validation, and request path mapping."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import load_json, sha256_file

SCHEMA = "reading-platform-topology/v1"

ROLE_TEACHER = "teacher"
ROLE_FORWARD_PROXY = "forward_proxy"
ROLE_REVERSE_PROXY = "reverse_proxy"
ROLE_JOB_QUEUE = "job_queue"

VALID_ROLES = {
    ROLE_TEACHER,
    ROLE_FORWARD_PROXY,
    ROLE_REVERSE_PROXY,
    ROLE_JOB_QUEUE,
}
REQUIRED_ROLES = {
    ROLE_FORWARD_PROXY,
    ROLE_REVERSE_PROXY,
    ROLE_JOB_QUEUE,
}

DIRECTION_UPLINK = "uplink"
DIRECTION_DOWNLINK = "downlink"
VALID_DIRECTIONS = {DIRECTION_UPLINK, DIRECTION_DOWNLINK}

ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


@dataclass
class Rejection:
    record_type: str
    record_id: str
    reason_code: str
    message: str
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_type": self.record_type,
            "record_id": self.record_id,
            "reason_code": self.reason_code,
            "message": self.message,
            "raw": self.raw,
        }


@dataclass
class Topology:
    raw: dict[str, Any]
    source_path: Path | None
    topology_version: str
    file_sha256: str | None
    nodes: dict[str, dict[str, Any]]
    edges: dict[str, dict[str, Any]]
    edge_order: list[str]
    rejections: list[Rejection]

    @property
    def required_roles_present(self) -> dict[str, bool]:
        present = {node["role"] for node in self.nodes.values()}
        return {role: role in present for role in sorted(REQUIRED_ROLES)}

    def node(self, node_id: str) -> dict[str, Any]:
        return self.nodes[node_id]

    def edge(self, edge_id: str) -> dict[str, Any]:
        return self.edges[edge_id]

    def outgoing_edges(self, node_id: str, direction: str | None = None) -> list[dict[str, Any]]:
        result = []
        for edge_id in self.edge_order:
            edge = self.edges[edge_id]
            if edge["source"] != node_id:
                continue
            if direction is not None and edge["direction"] != direction:
                continue
            result.append(edge)
        return result

    def find_path(
        self,
        start_id: str,
        target_id: str,
        direction: str | None = None,
    ) -> list[str]:
        """BFS over validated directed edges; returns edge IDs in traversal order."""
        if start_id not in self.nodes or target_id not in self.nodes:
            return []
        queue: list[tuple[str, list[str]]] = [(start_id, [])]
        visited = {start_id}
        while queue:
            current, path = queue.pop(0)
            if current == target_id:
                return path
            for edge in self.outgoing_edges(current, direction):
                next_node = edge["target"]
                if next_node in visited:
                    continue
                visited.add(next_node)
                queue.append((next_node, path + [edge["id"]]))
        return []

    def role_nodes(self, role: str) -> list[str]:
        return sorted(node_id for node_id, node in self.nodes.items() if node["role"] == role)


def valid_address(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        ipaddress.ip_address(value.strip())
    except ValueError:
        return False
    return True


def valid_port(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def _is_nonnegative_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0


def load_topology(path: Path | str) -> Topology:
    path = Path(path)
    raw = load_json(path)
    if not isinstance(raw, dict):
        raise ValueError("topology file must contain a JSON object")
    return parse_topology(
        raw,
        source_path=path,
        file_sha256=sha256_file(path) if path.exists() else None,
    )


def parse_topology(
    raw: dict[str, Any],
    source_path: Path | str | None = None,
    file_sha256: str | None = None,
) -> Topology:
    if not isinstance(raw.get("nodes"), list) or not isinstance(raw.get("edges"), list):
        raise ValueError("topology requires 'nodes' and 'edges' arrays")

    rejections: list[Rejection] = []
    nodes: dict[str, dict[str, Any]] = {}
    for index, node in enumerate(raw["nodes"]):
        record_id = str(node.get("id", f"node[{index}]")) if isinstance(node, dict) else f"node[{index}]"
        if not isinstance(node, dict):
            rejections.append(
                Rejection("node", record_id, "invalid_record", "node record must be an object")
            )
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str) or not ID_PATTERN.match(node_id):
            rejections.append(
                Rejection(
                    "node",
                    record_id,
                    "invalid_node_id",
                    "node id must be a non-empty stable identifier",
                    node,
                )
            )
            continue
        if node_id in nodes:
            rejections.append(
                Rejection(
                    "node",
                    node_id,
                    "duplicate_node_id",
                    f"duplicate node id {node_id!r}; later record skipped",
                    node,
                )
            )
            continue
        role = node.get("role")
        if role not in VALID_ROLES:
            rejections.append(
                Rejection(
                    "node",
                    node_id,
                    "invalid_role",
                    f"role {role!r} is not one of {sorted(VALID_ROLES)}",
                    node,
                )
            )
            continue
        address = node.get("address")
        if not valid_address(address):
            rejections.append(
                Rejection(
                    "node",
                    node_id,
                    "invalid_address",
                    f"address {address!r} is not a valid IPv4/IPv6 address",
                    node,
                )
            )
            continue
        port = node.get("port")
        if not valid_port(port):
            rejections.append(
                Rejection(
                    "node",
                    node_id,
                    "invalid_port",
                    f"port {port!r} must be an integer in [1, 65535]",
                    node,
                )
            )
            continue
        normalized = dict(node)
        normalized["address"] = address.strip()
        normalized["port"] = int(port)
        nodes[node_id] = normalized

    edges: dict[str, dict[str, Any]] = {}
    edge_order: list[str] = []
    for index, edge in enumerate(raw["edges"]):
        record_id = str(edge.get("id", f"edge[{index}]")) if isinstance(edge, dict) else f"edge[{index}]"
        if not isinstance(edge, dict):
            rejections.append(
                Rejection("edge", record_id, "invalid_record", "edge record must be an object")
            )
            continue
        edge_id = edge.get("id")
        if not isinstance(edge_id, str) or not ID_PATTERN.match(edge_id):
            rejections.append(
                Rejection(
                    "edge",
                    record_id,
                    "invalid_edge_id",
                    "edge id must be a non-empty stable identifier",
                    edge,
                )
            )
            continue
        if edge_id in edges:
            rejections.append(
                Rejection(
                    "edge",
                    edge_id,
                    "duplicate_edge_id",
                    f"duplicate edge id {edge_id!r}; later record skipped",
                    edge,
                )
            )
            continue
        source = edge.get("source")
        target = edge.get("target")
        if source not in nodes:
            rejections.append(
                Rejection(
                    "edge",
                    edge_id,
                    "missing_source_node",
                    f"source node {source!r} does not exist or was rejected",
                    edge,
                )
            )
            continue
        if target not in nodes:
            rejections.append(
                Rejection(
                    "edge",
                    edge_id,
                    "missing_target_node",
                    f"target node {target!r} does not exist or was rejected",
                    edge,
                )
            )
            continue
        if source == target:
            rejections.append(
                Rejection(
                    "edge",
                    edge_id,
                    "self_loop",
                    f"edge {edge_id!r} is a self-loop on {source!r}",
                    edge,
                )
            )
            continue
        direction = edge.get("direction")
        if direction not in VALID_DIRECTIONS:
            rejections.append(
                Rejection(
                    "edge",
                    edge_id,
                    "invalid_direction",
                    f"direction {direction!r} must be 'uplink' or 'downlink'",
                    edge,
                )
            )
            continue
        base_latency = edge.get("base_latency_ms")
        if not _is_nonnegative_number(base_latency):
            rejections.append(
                Rejection(
                    "edge",
                    edge_id,
                    "invalid_base_latency",
                    "base_latency_ms must be a non-negative number",
                    edge,
                )
            )
            continue
        normalized = dict(edge)
        normalized["base_latency_ms"] = float(base_latency)
        edges[edge_id] = normalized
        edge_order.append(edge_id)

    topology_version = str(raw.get("topology_version") or f"topo-{file_sha256[:12] if file_sha256 else 'unknown'}")
    return Topology(
        raw=raw,
        source_path=Path(source_path) if source_path else None,
        topology_version=topology_version,
        file_sha256=file_sha256,
        nodes=nodes,
        edges=edges,
        edge_order=edge_order,
        rejections=rejections,
    )


def default_teacher_node_id(teacher_id: str) -> str:
    return f"teacher-{teacher_id}"


def map_request_path(topology: Topology, request: dict[str, Any]) -> dict[str, Any]:
    """Map one request to the complete uplink + downlink directed segment sequence."""
    teacher_id = str(request.get("teacher_id") or "")
    teacher_node_id = str(
        request.get("teacher_node_id") or default_teacher_node_id(teacher_id)
    )
    queue_nodes = topology.role_nodes(ROLE_JOB_QUEUE)
    if not queue_nodes:
        raise ValueError("topology has no job_queue node")
    queue_node_id = str(request.get("queue_node_id") or queue_nodes[0])

    uplink_ids = topology.find_path(
        teacher_node_id, queue_node_id, direction=DIRECTION_UPLINK
    )
    downlink_ids = topology.find_path(
        queue_node_id, teacher_node_id, direction=DIRECTION_DOWNLINK
    )
    if not uplink_ids or not downlink_ids:
        raise ValueError(
            f"request {request.get('request_id')} has no complete bidirectional path: "
            f"teacher={teacher_node_id}, queue={queue_node_id}, "
            f"uplink={uplink_ids}, downlink={downlink_ids}"
        )
    edge_ids = uplink_ids + downlink_ids
    segments = []
    for order, edge_id in enumerate(edge_ids, start=1):
        edge = topology.edge(edge_id)
        segments.append(
            {
                "order": order,
                "edge_id": edge_id,
                "direction": edge["direction"],
                "source": edge["source"],
                "target": edge["target"],
                "base_latency_ms": edge["base_latency_ms"],
            }
        )
    return {
        "request_id": request.get("request_id"),
        "teacher_id": teacher_id,
        "teacher_node_id": teacher_node_id,
        "queue_node_id": queue_node_id,
        "uplink_edge_ids": uplink_ids,
        "downlink_edge_ids": downlink_ids,
        "edge_ids": edge_ids,
        "segments": segments,
    }


def build_path_mapping(topology: Topology, requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [map_request_path(topology, request) for request in requests]
