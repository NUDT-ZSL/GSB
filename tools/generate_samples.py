#!/usr/bin/env python3
"""Generate the fully artificial molecular-graph fixtures used by the demo."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


class GraphBuilder:
    def __init__(self, graph_id: str, name: str) -> None:
        self.graph: dict[str, Any] = {
            "id": graph_id,
            "name": name,
            "nodes": [],
            "edges": [],
        }
        self._nodes: dict[str, dict[str, Any]] = {}
        self._edge_counter = 0

    def node(self, node_id: str, features: list[float]) -> "GraphBuilder":
        node = {"id": node_id, "features": features, "degree": 0, "adjacency": []}
        self.graph["nodes"].append(node)
        self._nodes[node_id] = node
        return self

    def edge(
        self,
        edge_id: str,
        source: str,
        target: str,
        features: list[float],
        weight: float = 1.0,
    ) -> "GraphBuilder":
        self.graph["edges"].append(
            {
                "id": edge_id,
                "source": source,
                "target": target,
                "features": features,
                "weight": weight,
            }
        )
        self._nodes[source]["adjacency"].append({"neighbor": target, "edge": edge_id})
        self._nodes[source]["degree"] += 1
        if target != source:
            self._nodes[target]["adjacency"].append({"neighbor": source, "edge": edge_id})
            self._nodes[target]["degree"] += 1
        return self

    def config(self, config: dict[str, Any]) -> "GraphBuilder":
        self.graph["config"] = config
        return self


def single_atom() -> dict[str, Any]:
    return (
        GraphBuilder("single_atom", "single sodium ion")
        .node("Na0", [0.8, -0.2, 0.1])
        .graph
    )


def chain_butane() -> dict[str, Any]:
    return (
        GraphBuilder("chain_butane", "four-carbon chain")
        .node("C0", [-0.5, 0.2, 0.7])
        .node("C1", [0.1, 0.8, -0.3])
        .node("C2", [0.4, -0.6, 0.2])
        .node("C3", [-0.2, 0.3, 0.9])
        .edge("e01", "C0", "C1", [0.3, -0.1, 0.5])
        .edge("e12", "C1", "C2", [-0.4, 0.2, 0.6], 1.25)
        .edge("e23", "C2", "C3", [0.7, 0.1, -0.2])
        .graph
    )


def dense_ring() -> dict[str, Any]:
    builder = GraphBuilder("dense_ring", "seven-membered wheel")
    rim = [f"C{i}" for i in range(1, 8)]
    builder.node("C0", [0.9, 0.1, -0.3])
    for index, node_id in enumerate(rim, start=1):
        builder.node(node_id, [0.1 * index, -0.05 * index, 0.2])
    for index, node_id in enumerate(rim):
        builder.edge(f"spoke{index}", "C0", node_id, [0.2, 0.4, -0.1], 1.0)
        builder.edge(
            f"rim{index}",
            node_id,
            rim[(index + 1) % len(rim)],
            [-0.1, 0.15 * (index + 1), 0.3],
        )
    return builder.graph


def isolated_salt() -> dict[str, Any]:
    return (
        GraphBuilder("isolated_salt", "bonded pair plus isolated proton")
        .node("M0", [1.0, 0.0, -0.2])
        .node("O0", [-0.3, 0.6, 0.4])
        .node("H0", [0.2, 0.2, 0.2])
        .edge("e0", "M0", "O0", [0.5, -0.2, 0.1], 1.5)
        .graph
    )


def duplicate_bond(graph_id: str, policy: str | None = None) -> dict[str, Any]:
    builder = (
        GraphBuilder(graph_id, f"parallel bond sample ({policy or 'global policy'})")
        .node("C0", [0.2, 0.4, -0.1])
        .node("C1", [-0.6, 0.3, 0.8])
        .node("C2", [0.1, -0.2, 0.5])
        .edge("e0", "C0", "C1", [0.4, 0.1, -0.3])
        .edge("e1", "C0", "C1", [0.2, -0.5, 0.6], 0.75)
        .edge("e2", "C1", "C2", [-0.2, 0.7, 0.1])
    )
    if policy is not None:
        builder.config({"aggregation": {"duplicate_policy": policy}})
    return builder.graph


def self_loop_metal() -> dict[str, Any]:
    return (
        GraphBuilder("self_loop_metal", "metal center with declared self loop")
        .node("Fe0", [0.7, -0.4, 0.2])
        .node("O0", [-0.2, 0.5, 0.3])
        .node("C0", [0.4, 0.1, -0.7])
        .edge("loop0", "Fe0", "Fe0", [0.6, 0.2, -0.1], 0.8)
        .edge("e1", "Fe0", "O0", [0.3, -0.3, 0.5])
        .edge("e2", "O0", "C0", [-0.1, 0.4, 0.2], 1.1)
        .graph
    )


def saturation_stress() -> dict[str, Any]:
    builder = (
        GraphBuilder("saturation_stress", "six high-weight bonds around sulfur")
        .node("S0", [0.3, 0.3, 0.3])
    )
    for index in range(6):
        node_id = f"C{index}"
        builder.node(node_id, [0.05 * index, -0.02 * index, 0.1])
        builder.edge(f"s{index}", "S0", node_id, [1.0, 0.5, -0.25], 40.0)
    return builder.graph


def revision_demo_v1() -> dict[str, Any]:
    return (
        GraphBuilder("revision_demo_v1", "degree-shift revision demo (before)")
        .node("R0", [0.2, 0.1, 0.0])
        .node("R1", [0.3, -0.1, 0.2])
        .node("R2", [-0.2, 0.4, 0.1])
        .node("R3", [0.5, 0.0, -0.2])
        .node("R4", [-0.4, 0.2, 0.3])
        .node("R5", [0.1, 0.6, -0.3])
        .node("R6", [-0.1, -0.3, 0.5])
        .edge("r0", "R0", "R1", [0.2, 0.1, -0.1])
        .edge("r1", "R1", "R2", [-0.2, 0.3, 0.4])
        .edge("r2", "R2", "R3", [0.5, -0.2, 0.1])
        .edge("r3", "R3", "R4", [0.1, 0.2, -0.4])
        .graph
    )


def revision_demo_v2() -> dict[str, Any]:
    before = revision_demo_v1()
    before["id"] = "revision_demo_v2"
    before["name"] = "degree-shift revision demo (after)"
    builder = GraphBuilder("revision_demo_v2", before["name"])
    builder.graph = before
    builder._nodes = {node["id"]: node for node in before["nodes"]}
    for index in range(5):
        builder.edge(
            f"hub{index}",
            "R5",
            f"R{index}",
            [0.15, -0.1 * index, 0.2],
            0.9,
        )
    return builder.graph


def invalid_graphs() -> list[dict[str, Any]]:
    bad_degree = single_atom()
    bad_degree["id"] = "invalid_degree"
    bad_degree["nodes"][0]["degree"] = 1

    dangling = chain_butane()
    dangling["id"] = "invalid_dangling_edge"
    dangling["nodes"][0]["adjacency"][0]["edge"] = "missing_edge"

    out_of_range = chain_butane()
    out_of_range["id"] = "invalid_neighbor"
    out_of_range["nodes"][0]["adjacency"][0]["neighbor"] = "X9"

    duplicate_error = duplicate_bond("invalid_duplicate", "error")

    endpoint_mismatch = chain_butane()
    endpoint_mismatch["id"] = "invalid_endpoint"
    endpoint_mismatch["edges"][0]["target"] = "C3"

    return [bad_degree, dangling, out_of_range, duplicate_error, endpoint_mismatch]


def main() -> None:
    graphs = [
        single_atom(),
        chain_butane(),
        dense_ring(),
        isolated_salt(),
        duplicate_bond("duplicate_bond_merge", "merge"),
        duplicate_bond("duplicate_bond_dedupe", "dedupe"),
        self_loop_metal(),
        saturation_stress(),
        revision_demo_v1(),
        revision_demo_v2(),
    ]
    catalog = {
        "schema_version": 1,
        "description": "Artificial molecular graphs for fused deterministic neighborhood aggregation.",
        "aggregation": {
            "neighbor_feature_scale": 0.125,
            "self_loop_coefficient": 0.5,
            "duplicate_policy": "merge",
            "tolerance": 1e-12,
            "buckets": [
                {"name": "low", "min_degree": 0, "max_degree": 1},
                {"name": "medium", "min_degree": 2, "max_degree": 4},
                {"name": "high", "min_degree": 5, "max_degree": None},
            ],
        },
        "precision": {
            "mode": "low",
            "fraction_bits": 10,
            "accumulator_limit": 128.0,
            "compensated_sum": True,
            "empty_neighborhood_contribution": [0.05, 0.05, 0.05],
        },
        "graphs": graphs,
        "update_pairs": [
            {
                "before": "revision_demo_v1",
                "after": "revision_demo_v2",
                "description": "R5 changes from isolated to a five-neighbor hub.",
            }
        ],
    }
    invalid_catalog = copy.deepcopy(
        {
            "schema_version": 1,
            "description": "Invalid graphs used to verify locatable validation errors.",
            "aggregation": catalog["aggregation"],
            "precision": catalog["precision"],
            "graphs": invalid_graphs(),
        }
    )
    SAMPLES.mkdir(parents=True, exist_ok=True)
    (SAMPLES / "molecular_graphs.json").write_text(
        json.dumps(catalog, indent=2) + "\n",
        encoding="utf-8",
    )
    (SAMPLES / "invalid_molecular_graphs.json").write_text(
        json.dumps(invalid_catalog, indent=2) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
