"""Topology loading and structural validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import Edge, NODE_KINDS, NodeRecord, Topology


class TopologyError(ValueError):
    pass


def _node(
    node_id: str,
    kind: str,
    *,
    lab_id: str = "",
    group_id: str = "",
    gateway_id: str = "",
    instrument_id: str = "",
    payload: dict[str, Any] | None = None,
) -> NodeRecord:
    return NodeRecord(
        node_id=node_id,
        kind=kind,
        lab_id=lab_id,
        group_id=group_id,
        gateway_id=gateway_id,
        instrument_id=instrument_id,
        payload=payload or {},
    )


def load_topology(path: str | Path) -> Topology:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return topology_from_dict(data)


def topology_from_dict(data: dict[str, Any]) -> Topology:
    nodes: dict[str, NodeRecord] = {}
    duplicate_nodes: list[str] = []

    def add(node: NodeRecord) -> None:
        if node.node_id in nodes:
            duplicate_nodes.append(node.node_id)
            return
        nodes[node.node_id] = node

    for item in data.get("labs", []):
        add(_node(str(item["lab_id"]), "lab", lab_id=str(item["lab_id"]), payload=item))
    for item in data.get("gateways", []):
        add(
            _node(
                str(item["gateway_id"]),
                "gateway",
                lab_id=str(item.get("lab_id", "")),
                gateway_id=str(item["gateway_id"]),
                payload=item,
            )
        )
    for item in data.get("groups", []):
        add(
            _node(
                str(item["group_id"]),
                "group",
                lab_id=str(item.get("lab_id", "")),
                group_id=str(item["group_id"]),
                gateway_id=str(item.get("gateway_id", "")),
                payload=item,
            )
        )
    for item in data.get("instruments", []):
        add(
            _node(
                str(item["instrument_id"]),
                "instrument",
                lab_id=str(item.get("lab_id", "")),
                group_id=str(item.get("group_id", "")),
                gateway_id=str(item.get("gateway_id", "")),
                instrument_id=str(item["instrument_id"]),
                payload=item,
            )
        )
    if duplicate_nodes:
        raise TopologyError("duplicate topology node ids: " + ", ".join(sorted(duplicate_nodes)))

    edges: list[Edge] = []
    edge_by_id: dict[str, Edge] = {}
    adjacency: dict[str, set[str]] = {node_id: set() for node_id in nodes}
    problems: list[str] = []
    for item in data.get("edges", []):
        edge = Edge(
            edge_id=str(item["edge_id"]),
            source=str(item["source"]),
            target=str(item["target"]),
            kind=str(item.get("kind", "unknown")),
        )
        if edge.edge_id in edge_by_id:
            problems.append(f"duplicate edge id {edge.edge_id}")
            continue
        if edge.source not in nodes:
            problems.append(f"edge {edge.edge_id} has unknown source {edge.source}")
        if edge.target not in nodes:
            problems.append(f"edge {edge.edge_id} has unknown target {edge.target}")
        if edge.source == edge.target:
            problems.append(f"edge {edge.edge_id} is a self-loop")
        if problems and problems[-1].startswith(f"edge {edge.edge_id}"):
            continue
        if edge.source not in nodes or edge.target not in nodes:
            continue
        edge_by_id[edge.edge_id] = edge
        edges.append(edge)
        adjacency[edge.source].add(edge.target)
        adjacency[edge.target].add(edge.source)
    if problems:
        raise TopologyError("; ".join(problems))

    for node_id, node in nodes.items():
        if not node.lab_id:
            problems.append(f"node {node_id} has no lab_id")
        if node.kind != "lab" and node.lab_id not in nodes:
            problems.append(f"node {node_id} references unknown lab {node.lab_id}")
        if node.kind == "instrument":
            if node.group_id not in nodes:
                problems.append(f"instrument {node_id} references unknown group {node.group_id}")
            if node.gateway_id not in nodes:
                problems.append(f"instrument {node_id} references unknown gateway {node.gateway_id}")
        if node.kind == "group" and node.gateway_id and node.gateway_id not in nodes:
            problems.append(f"group {node_id} references unknown gateway {node.gateway_id}")
    if problems:
        raise TopologyError("; ".join(problems))

    window_width = float(data.get("window_width", 60.0))
    similarity_threshold = float(data.get("similarity_threshold", 0.55))
    if window_width <= 0:
        raise TopologyError("window_width must be positive")
    if not 0 < similarity_threshold <= 2:
        raise TopologyError("similarity_threshold must be in (0, 2]")

    return Topology(
        raw=data,
        nodes=nodes,
        edges=edges,
        adjacency=adjacency,
        edge_by_id=edge_by_id,
        window_width=window_width,
        similarity_threshold=similarity_threshold,
    )


def validate_topology_structure(tp: Topology) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for node_id, node in tp.nodes.items():
        if node.kind not in NODE_KINDS:
            findings.append(
                {
                    "code": "unknown_node_kind",
                    "severity": "error",
                    "node_id": node_id,
                    "detail": f"node kind {node.kind!r} is not recognised",
                }
            )
        if node.kind != "lab" and node.lab_id and not tp.distance(node_id, node.lab_id):
            findings.append(
                {
                    "code": "node_unreachable_from_lab",
                    "severity": "error",
                    "node_id": node_id,
                    "detail": f"node {node_id} cannot reach declared lab {node.lab_id}",
                }
            )
        if node.kind == "instrument":
            if node.group_id and node.group_id not in tp.adjacency.get(node_id, set()):
                findings.append(
                    {
                        "code": "instrument_group_edge_missing",
                        "severity": "error",
                        "node_id": node_id,
                        "edge": tp.expected_edge(node_id, node.group_id),
                        "detail": (
                            f"instrument {node_id} declares group {node.group_id} but the "
                            f"declared edge {tp.expected_edge(node_id, node.group_id)} is missing"
                        ),
                    }
                )
            if node.gateway_id and node.gateway_id not in tp.adjacency.get(node_id, set()):
                findings.append(
                    {
                        "code": "instrument_gateway_edge_missing",
                        "severity": "error",
                        "node_id": node_id,
                        "edge": tp.expected_edge(node_id, node.gateway_id),
                        "detail": (
                            f"instrument {node_id} declares gateway {node.gateway_id} but the "
                            f"declared edge {tp.expected_edge(node_id, node.gateway_id)} is missing"
                        ),
                    }
                )
            if node.group_id and not tp.distance(node_id, node.group_id):
                findings.append(
                    {
                        "code": "instrument_unreachable_from_group",
                        "severity": "error",
                        "node_id": node_id,
                        "edge": tp.expected_edge(node_id, node.group_id),
                        "detail": (
                            f"instrument {node_id} cannot reach declared group {node.group_id}; "
                            f"expected edge {tp.expected_edge(node_id, node.group_id)}"
                        ),
                    }
                )
            if node.gateway_id and not tp.distance(node_id, node.gateway_id):
                findings.append(
                    {
                        "code": "instrument_unreachable_from_gateway",
                        "severity": "error",
                        "node_id": node_id,
                        "edge": tp.expected_edge(node_id, node.gateway_id),
                        "detail": (
                            f"instrument {node_id} cannot reach declared gateway {node.gateway_id}; "
                            f"expected edge {tp.expected_edge(node_id, node.gateway_id)}"
                        ),
                    }
                )
        if node.kind == "gateway" and node.lab_id and not tp.distance(node_id, node.lab_id):
            findings.append(
                {
                    "code": "gateway_unreachable_from_lab",
                    "severity": "error",
                    "gateway_id": node_id,
                    "edge": tp.expected_edge(node_id, node.lab_id),
                    "detail": f"gateway {node_id} is not adjacent to lab {node.lab_id}",
                }
            )
        if node.kind == "gateway" and node.lab_id and node.lab_id not in tp.adjacency.get(node_id, set()):
            findings.append(
                {
                    "code": "gateway_lab_edge_missing",
                    "severity": "error",
                    "gateway_id": node_id,
                    "node_id": node_id,
                    "edge": tp.expected_edge(node_id, node.lab_id),
                    "detail": (
                        f"gateway {node_id} declares lab {node.lab_id} but the declared "
                        f"edge {tp.expected_edge(node_id, node.lab_id)} is missing"
                    ),
                }
            )
        if node.kind == "group" and node.gateway_id:
            if node.gateway_id not in tp.adjacency.get(node_id, set()):
                findings.append(
                    {
                        "code": "group_gateway_edge_missing",
                        "severity": "error",
                        "node_id": node_id,
                        "gateway_id": node.gateway_id,
                        "edge": tp.expected_edge(node_id, node.gateway_id),
                        "detail": (
                            f"group {node_id} declares gateway {node.gateway_id} but the "
                            f"declared edge {tp.expected_edge(node_id, node.gateway_id)} is missing"
                        ),
                    }
                )
    return findings
