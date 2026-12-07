from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any

from woodgrade.model import digest_json, write_json


def _service(
    service_id: str,
    name: str,
    capacity: float,
    recovery_cost: float,
) -> dict[str, Any]:
    return {
        "id": service_id,
        "type": "service",
        "name": name,
        "capacity": capacity,
        "recovery_cost": recovery_cost,
    }


def _edge(edge_id: str, source: str, target: str) -> dict[str, Any]:
    return {
        "id": edge_id,
        "source": source,
        "target": target,
        "kind": "dependency",
    }


def build_scenario(seed: int = 42) -> dict[str, Any]:
    rng = random.Random(seed)
    section_names = {
        "section:S1": "一级材质分级区段",
        "section:S2": "二级尺寸分级区段",
        "section:S3": "表面缺陷复核区段",
        "section:S4": "含水率与密度分级区段",
        "section:S5": "端面质量分级区段",
    }
    capacities = {
        "section:S1": rng.randint(22, 26),
        "section:S2": rng.randint(16, 20),
        "section:S3": rng.randint(11, 13),
        "section:S4": rng.randint(15, 18),
        "section:S5": rng.randint(13, 15),
    }
    raw_weights = [0.28, 0.22, 0.16, 0.18, 0.16]
    weights = [max(0.01, value + rng.uniform(-0.012, 0.012)) for value in raw_weights]
    weight_total = sum(weights)
    section_ids = list(section_names)

    nodes: list[dict[str, Any]] = []
    for section_id in section_ids:
        nodes.append(
            {
                "id": section_id,
                "type": "section",
                "name": section_names[section_id],
            }
        )

    service_specs = [
        ("svc:edge-timeout", "边缘采集检测服务", 32, 3.0),
        ("svc:frame-normalizer", "木料帧归一化服务", 34, 2.0),
        ("svc:quality-hub", "质量特征汇聚服务", 36, 2.0),
        ("svc:dimension-eval", "尺寸检测评估服务", capacities["section:S4"], 2.0),
        ("svc:defect-eval", "缺陷检测评估服务", capacities["section:S5"], 4.0),
        ("svc:grade-fusion", "分级融合服务", 36, 2.0),
        ("svc:sort-actuator", "分级执行服务", 30, 3.0),
        ("svc:audit-trail", "检测追溯服务", capacities["section:S3"], 5.0),
        ("svc:fallback-probe", "备用链路探测服务", 16, 1.0),
    ]
    for service_id, name, capacity, recovery_cost in service_specs:
        nodes.append(_service(service_id, name, capacity, recovery_cost))

    backup_s2_capacity = max(1, int(capacities["section:S2"] * 0.66))
    backup_s4_capacity = max(1, int(capacities["section:S4"] * 0.68))
    nodes.extend(
        [
            {
                "id": "link:primary",
                "type": "link",
                "name": "主检测采集链路",
                "capacity": 48,
            },
            {
                "id": "link:bypass-s2",
                "type": "link",
                "name": "S2 备用导流链路",
                "capacity": backup_s2_capacity,
            },
            {
                "id": "link:bypass-s4",
                "type": "link",
                "name": "S4 备用导流链路",
                "capacity": backup_s4_capacity,
            },
            {
                "id": "link:probe",
                "type": "link",
                "name": "旁路探测链路",
                "capacity": 8,
            },
        ]
    )

    edges = [
        _edge("E001", "link:primary", "svc:edge-timeout"),
        _edge("E002", "svc:edge-timeout", "svc:frame-normalizer"),
        _edge("E003", "svc:frame-normalizer", "svc:quality-hub"),
        _edge("E004", "svc:quality-hub", "svc:dimension-eval"),
        _edge("E005", "svc:quality-hub", "svc:defect-eval"),
        _edge("E006", "svc:dimension-eval", "svc:grade-fusion"),
        _edge("E007", "svc:defect-eval", "svc:grade-fusion"),
        _edge("E008", "svc:grade-fusion", "svc:sort-actuator"),
        _edge("E009", "svc:grade-fusion", "svc:audit-trail"),
        _edge("E010", "link:probe", "svc:fallback-probe"),
        _edge("E011", "svc:sort-actuator", "section:S1"),
        _edge("E012", "svc:sort-actuator", "section:S2"),
        _edge("E013", "svc:audit-trail", "section:S3"),
        _edge("E014", "svc:dimension-eval", "section:S4"),
        _edge("E015", "svc:defect-eval", "section:S5"),
    ]

    sections = []
    for index, section_id in enumerate(section_ids):
        capacity = capacities[section_id]
        sections.append(
            {
                "id": section_id,
                "name": section_names[section_id],
                "declared_capacity": capacity,
                "capacity": capacity,
                "rate_limit": capacity,
                "weight": round(weights[index] / weight_total, 6),
            }
        )

    detection_events = []
    detection_counter = 0
    for tick in range(1, 16):
        for section_id in section_ids:
            detection_counter += 1
            count = max(1, int(capacities[section_id] * rng.uniform(0.86, 0.99)))
            if section_id in {"section:S1", "section:S2"}:
                service_id = "svc:sort-actuator"
            elif section_id == "section:S3":
                service_id = "svc:audit-trail"
            elif section_id == "section:S4":
                service_id = "svc:dimension-eval"
            else:
                service_id = "svc:defect-eval"
            detection_events.append(
                {
                    "id": f"D{detection_counter:04d}",
                    "time": tick,
                    "section": section_id,
                    "service": service_id,
                    "count": count,
                }
            )

    control_events = [
        {
            "id": "C001",
            "time": 1,
            "type": "fault",
            "target": "svc:edge-timeout",
            "note": "链式根服务首次突发超时",
        },
        {
            "id": "C002",
            "time": 4,
            "type": "recovery",
            "target": "svc:edge-timeout",
            "cost": 3.0,
        },
        {
            "id": "C003",
            "time": 6,
            "type": "fault",
            "target": "svc:dimension-eval",
            "note": "菱形左分支故障",
        },
        {
            "id": "C004",
            "time": 6,
            "type": "fault",
            "target": "svc:defect-eval",
            "note": "菱形右分支同刻故障",
        },
        {
            "id": "C005",
            "time": 6,
            "type": "fault",
            "target": "svc:audit-trail",
            "note": "同刻第三处追溯服务故障",
        },
        {
            "id": "C006",
            "time": 9,
            "type": "recovery",
            "target": "svc:dimension-eval",
            "cost": 2.0,
        },
        {
            "id": "C007",
            "time": 9,
            "type": "recovery",
            "target": "svc:defect-eval",
            "cost": 4.0,
        },
        {
            "id": "C008",
            "time": 11,
            "type": "recovery",
            "target": "svc:audit-trail",
            "cost": 5.0,
        },
        {
            "id": "C009",
            "time": 13,
            "type": "fault",
            "target": "link:primary",
            "note": "主采集链路故障",
        },
        {
            "id": "C010",
            "time": 15,
            "type": "recovery",
            "target": "link:primary",
            "cost": 4.0,
        },
    ]

    config = {
        "rate_limits": {section["id"]: section["rate_limit"] for section in sections},
        "bypass": {
            "section:S2": "link:bypass-s2",
            "section:S4": "link:bypass-s4",
        },
        "threshold_sweep": [0.25, 0.5, 0.75, 1.0],
        "tie_break_preference": "throttle",
        "recovery_costs": {
            "link:primary": 4.0,
            "svc:edge-timeout": 3.0,
            "svc:dimension-eval": 2.0,
            "svc:defect-eval": 4.0,
            "svc:audit-trail": 5.0,
        },
        "definitions": {
            "edge_direction": "source failure propagates to target",
            "detection_window": "detections are evaluated with the state of the latest control event at or before their logical time",
            "throttle_threshold": "maximum accepted detection count per section per detection time slice",
            "bypass_capacity": "maximum diverted detection count per backup link per detection time slice",
            "weighted_availability_loss": "sum(business_weight * blocked_ratio) / sum(business_weight)",
        },
    }

    scenario = {
        "seed": seed,
        "graph": {"nodes": nodes, "edges": edges},
        "ledger": {"sections": sections},
        "detection_events": detection_events,
        "control_events": control_events,
        "config": config,
        "coverage": {
            "chain_dependency": ["link:primary", "svc:edge-timeout", "svc:frame-normalizer", "svc:quality-hub", "svc:grade-fusion", "svc:sort-actuator"],
            "diamond_dependency": ["svc:quality-hub", "svc:dimension-eval", "svc:defect-eval", "svc:grade-fusion"],
            "simultaneous_multi_fault": {
                "time": 6,
                "targets": ["svc:dimension-eval", "svc:defect-eval", "svc:audit-trail"],
            },
        },
    }
    return scenario


def write_scenario(scenario: dict[str, Any], output_dir: str | Path) -> dict[str, Any]:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    split_files = {
        "graph.json": scenario["graph"],
        "ledger.json": scenario["ledger"],
        "detection_events.json": scenario["detection_events"],
        "control_events.json": scenario["control_events"],
        "config.json": scenario["config"],
    }
    for filename, value in split_files.items():
        write_json(target / filename, value)
    write_json(target / "scenario.json", scenario)
    manifest = {
        "schema": "woodgrade-scenario-manifest-v1",
        "seed": scenario["seed"],
        "coverage": scenario["coverage"],
        "scenario_digest": digest_json(scenario),
        "files": {
            filename: digest_json(value) for filename, value in sorted(split_files.items())
        },
    }
    write_json(target / "manifest.json", manifest)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a deterministic wood-grading fault scenario")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", default="artifacts/sample")
    args = parser.parse_args()
    scenario = build_scenario(args.seed)
    manifest = write_scenario(scenario, args.out)
    print(
        json.dumps(
            {
                "status": "generated",
                "seed": args.seed,
                "out": str(Path(args.out)),
                "scenario_digest": manifest["scenario_digest"],
                "nodes": len(scenario["graph"]["nodes"]),
                "edges": len(scenario["graph"]["edges"]),
                "control_events": len(scenario["control_events"]),
                "detection_events": len(scenario["detection_events"]),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
