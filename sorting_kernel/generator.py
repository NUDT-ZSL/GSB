"""Deterministic known-bottleneck sample generator.

The default seed drives a stable fingerprint and the curated peak-hour
backbone.  The backbone deliberately contains:

* a three-segment upstream diffusion chain ending at edge ``E_M1``;
* edge ``E_M1`` with capacity 2 and a dense D1 burst;
* device ``SORT_D1`` with a known failure window;
* bypass edges from D1/J_MERGE to active D2;
* independent D2/D3 background flows for SLA and utilization grouping.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from .model import json_dumps


DEFAULT_SEED = 20261205


def _node(node_id: str, name: str, kind: str, device: dict[str, Any] | None = None) -> dict[str, Any]:
    node: dict[str, Any] = {"id": node_id, "name": name, "kind": kind}
    if device is not None:
        node["device"] = device
    return node


def _device(device_id: str, node_id: str, rate: int | float, capacity: int, priority: int, name: str) -> dict[str, Any]:
    return {
        "id": device_id,
        "node": node_id,
        "name": name,
        "rate": rate,
        "capacity": capacity,
        "priority": priority,
        "queue_mode": "priority",
    }


def _edge(edge_id: str, source: str, target: str, length: int, speed: int, capacity: int, name: str) -> dict[str, Any]:
    return {
        "id": edge_id,
        "from": source,
        "to": target,
        "length": length,
        "speed": speed,
        "capacity": capacity,
        "name": name,
    }


def _package(
    package_id: str,
    arrival: int,
    origin: str,
    destination: str,
    priority: int,
    deadline: int,
    zone: str,
) -> dict[str, Any]:
    return {
        "id": package_id,
        "arrival_time": arrival,
        "origin": origin,
        "destination": destination,
        "priority": priority,
        "deadline": deadline,
        "metadata": {"zone": zone, "generated_by": "deterministic_sample"},
    }


def build_sample_dict(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    rng = random.Random(seed)
    seed_fingerprint = rng.randrange(10_000_000_000, 99_999_999_999)

    nodes = [
        _node("SRC_A", "A线入库口", "source"),
        _node("SRC_B", "B线入库口", "source"),
        _node("J_A", "A线上游节点", "junction"),
        _node("J_MERGE", "双线汇合节点", "junction"),
        _node("D1", "1号分拣口", "sorting", _device("SORT_D1", "D1", 1, 4, 1, "1号分拣设备")),
        _node("D2", "2号分拣口", "sorting", _device("SORT_D2", "D2", 2, 2, 2, "2号分拣设备（快速）")),
        _node("D3", "3号分拣口", "sorting", _device("SORT_D3", "D3", 1, 5, 3, "3号分拣设备")),
    ]

    edges = [
        _edge("E_A1", "SRC_A", "J_A", 6, 2, 3, "A线前段"),
        _edge("E_A2", "J_A", "J_MERGE", 10, 2, 3, "A线后段"),
        _edge("E_B1", "SRC_B", "J_MERGE", 8, 2, 3, "B线汇入段"),
        _edge("E_M1", "J_MERGE", "D1", 12, 2, 2, "汇合后主送1号口"),
        _edge("E_M2", "J_MERGE", "D2", 14, 2, 3, "主送2号口线路"),
        _edge("E_M3", "J_MERGE", "D3", 18, 2, 3, "主送3号口线路"),
        _edge("E_BP12", "D1", "D2", 6, 2, 2, "1号口绕行2号口"),
        _edge("E_BP13", "D1", "D3", 10, 2, 2, "1号口绕行3号口"),
    ]

    packages = [
        # D1 dense burst: release one package per logical time.
        _package("P001", 0, "SRC_A", "D1", 1, 18, "ZONE_D1"),
        _package("P002", 1, "SRC_A", "D1", 2, 19, "ZONE_D1"),
        _package("P003", 2, "SRC_A", "D1", 2, 20, "ZONE_D1"),
        _package("P004", 3, "SRC_A", "D1", 3, 21, "ZONE_D1"),
        _package("P005", 4, "SRC_A", "D1", 1, 22, "ZONE_D1"),
        _package("P006", 5, "SRC_A", "D1", 2, 23, "ZONE_D1"),
        _package("P007", 6, "SRC_A", "D1", 3, 24, "ZONE_D1"),
        _package("P008", 7, "SRC_A", "D1", 2, 25, "ZONE_D1"),
        # D2 background flow from B line.
        _package("P009", 0, "SRC_B", "D2", 1, 12, "ZONE_D2"),
        _package("P010", 2, "SRC_B", "D2", 2, 14, "ZONE_D2"),
        _package("P011", 4, "SRC_B", "D2", 3, 16, "ZONE_D2"),
        _package("P012", 6, "SRC_B", "D2", 2, 18, "ZONE_D2"),
        # D3 background flow from B line.
        _package("P013", 12, "SRC_B", "D3", 2, 28, "ZONE_D3"),
        _package("P014", 14, "SRC_B", "D3", 1, 30, "ZONE_D3"),
        _package("P015", 16, "SRC_B", "D3", 3, 32, "ZONE_D3"),
        _package("P016", 18, "SRC_B", "D3", 2, 34, "ZONE_D3"),
    ]

    events = [
        {
            "id": "EVT_D1_FAILURE",
            "type": "failure",
            "device_id": "SORT_D1",
            "start": 12,
            "end": 36,
            "reason": "1号分拣口驱动电机故障，启动绕行与改派",
        }
    ]

    truth = build_truth()
    scenario = {
        "name": "晚高峰已知瓶颈与故障样本",
        "seed": seed,
        "seed_fingerprint": seed_fingerprint,
        "nodes": nodes,
        "edges": edges,
        "packages": packages,
        "events": events,
        "truth": truth,
    }
    return scenario


def build_truth() -> dict[str, Any]:
    """Hand-annotated acceptance truth for the curated default backbone."""
    return {
        "description": "固定种子样本的关键真值；时刻单位为逻辑分钟，内部按分数精确推演。",
        "known_capacity_bottleneck": {
            "edge_id": "E_M1",
            "resource_type": "edge",
            "capacity": 2,
            "travel_time": 6,
            "expected_congestion_start": 9,
            "expected_congestion_end_with_fault": 21,
            "expected_no_fault_congestion_end": 32,
            "note": "t=9 时 E_M1 在途达到容量 2；故障在 t=12 后使部分 D1 包裹改走 D2/绕行边，故障样本中的 E_M1 拥堵于 t=21 释放；无故障时持续到 t=32。",
        },
        "known_fault": {
            "event_id": "EVT_D1_FAILURE",
            "device_id": "SORT_D1",
            "start": 12,
            "end": 36,
            "affected_package_ids": [f"P{index:03d}" for index in range(1, 9)],
            "expected_decision": "rerouted",
            "expected_alternative_device_id": "SORT_D2",
            "expected_adjusted_completions": {
                "P001": 17.5,
                "P002": 18.5,
                "P003": 20.5,
                "P004": 23.5,
                "P005": 24.5,
                "P006": 29.5,
                "P007": 25.5,
                "P008": 26.5,
            },
        },
        "expected_congestion_intervals": [
            {"resource_type": "edge", "resource_id": "E_A1", "start": 2, "end": 8},
            {"resource_type": "edge", "resource_id": "E_A2", "start": 5, "end": 15},
            {"resource_type": "edge", "resource_id": "E_M2", "start": 8, "end": 15},
            {"resource_type": "edge", "resource_id": "E_M1", "start": 9, "end": 21},
            {"resource_type": "edge", "resource_id": "E_BP12", "start": 15, "end": 17},
            {"resource_type": "device", "resource_id": "SORT_D2", "start": 18, "end": 18.5},
            {"resource_type": "edge", "resource_id": "E_M2", "start": 19, "end": 20},
            {"resource_type": "edge", "resource_id": "E_M3", "start": 20, "end": 27},
            {"resource_type": "edge", "resource_id": "E_BP12", "start": 21, "end": 23},
        ],
        "expected_failure_impacts": [
            {
                "package_id": f"P{index:03d}",
                "event_id": "EVT_D1_FAILURE",
                "decision": "rerouted",
                "alternative_device_id": "SORT_D2",
            }
            for index in range(1, 9)
        ],
        "expected_violation_package_ids": ["P003", "P004", "P005", "P006", "P007", "P008", "P012", "P016"],
        "manual_no_fault_checks": [
            {
                "package_id": "P001",
                "route_edge_ids": ["E_A1", "E_A2", "E_M1"],
                "edge_travel_sum": 3 + 5 + 6,
                "arrival_at_D1": 14,
                "sort_start": 14,
                "sort_complete": 15,
            },
            {
                "package_id": "P002",
                "route_edge_ids": ["E_A1", "E_A2", "E_M1"],
                "edge_travel_sum": 3 + 5 + 6,
                "arrival_at_D1": 15,
                "sort_start": 15,
                "sort_complete": 16,
            },
            {
                "package_id": "P003",
                "route_edge_ids": ["E_A1", "E_A2", "E_M1"],
                "arrival_at_D1": 20,
                "sort_start": 20,
                "sort_complete": 21,
            },
            {
                "package_id": "P004",
                "route_edge_ids": ["E_A1", "E_A2", "E_M1"],
                "arrival_at_D1": 21,
                "sort_start": 21,
                "sort_complete": 22,
            },
            {
                "package_id": "P005",
                "route_edge_ids": ["E_A1", "E_A2", "E_M1"],
                "arrival_at_D1": 26,
                "sort_start": 26,
                "sort_complete": 27,
            },
            {
                "package_id": "P006",
                "route_edge_ids": ["E_A1", "E_A2", "E_M1"],
                "arrival_at_D1": 27,
                "sort_start": 27,
                "sort_complete": 28,
            },
            {
                "package_id": "P007",
                "route_edge_ids": ["E_A1", "E_A2", "E_M1"],
                "arrival_at_D1": 32,
                "sort_start": 32,
                "sort_complete": 33,
            },
            {
                "package_id": "P008",
                "route_edge_ids": ["E_A1", "E_A2", "E_M1"],
                "arrival_at_D1": 33,
                "sort_start": 33,
                "sort_complete": 34,
            },
        ],
    }


def generate_sample(seed: int = DEFAULT_SEED, output_dir: str | Path | None = None) -> dict[str, Any]:
    scenario = build_sample_dict(seed)
    if output_dir is None:
        return scenario
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    topology = {
        "name": scenario["name"],
        "seed": seed,
        "nodes": scenario["nodes"],
        "edges": scenario["edges"],
    }
    packages_doc = {"packages": scenario["packages"]}
    events_doc = {"events": scenario["events"]}
    truth = scenario["truth"]

    files = {
        "scenario.json": scenario,
        "topology.json": topology,
        "packages.json": packages_doc,
        "events.json": events_doc,
        "truth.json": truth,
    }
    for filename, payload in files.items():
        (out / filename).write_text(json_dumps(payload) + "\n", encoding="utf-8")
    return scenario


def generate_and_write_default(base_dir: str | Path = "samples") -> Path:
    out = Path(base_dir) / f"known_peak_seed_{DEFAULT_SEED}"
    generate_sample(DEFAULT_SEED, out)
    return out
