#!/usr/bin/env python3
"""Generate the fixed-seed scenario inputs used by the demo and tests."""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any


SEED = 20261129
BASE_TIME = "2026-11-29T08:00:00+08:00"


def _service(
    record_id: str,
    service_id: str,
    name: str,
    dc: str,
    team: str,
    level: int,
    stages: dict[str, dict[str, Any]],
    stations: list[str],
) -> dict[str, Any]:
    return {
        "record_id": record_id,
        "service_id": service_id,
        "name": name,
        "dc": dc,
        "team": team,
        "business_level": level,
        "stages": stages,
        "stations": stations,
    }


def build_documents() -> dict[str, Any]:
    all_stations = [f"ST-{index:03d}" for index in range(1, 7)]
    services = [
        _service(
            "REG-SVC-001",
            "svc-gateway",
            "Service portal gateway",
            "dc-east",
            "gateway-oncall",
            5,
            {
                "query": {"weight": 0.25, "required": False},
                "order_acceptance": {"weight": 0.25, "required": False},
                "transfer_dispatch": {"weight": 0.25, "required": False},
            },
            all_stations,
        ),
        _service(
            "REG-SVC-002",
            "svc-catalog",
            "Spare-part catalog",
            "dc-east",
            "catalog-oncall",
            5,
            {
                "query": {"weight": 1.0, "required": True},
                "order_acceptance": {"weight": 0.15, "required": False},
            },
            all_stations[:4],
        ),
        _service(
            "REG-SVC-003",
            "svc-inventory",
            "Inventory availability",
            "dc-north",
            "inventory-oncall",
            4,
            {
                "query": {"weight": 0.55, "required": False},
                "order_acceptance": {"weight": 0.75, "required": True},
                "transfer_dispatch": {"weight": 0.2, "required": False},
            },
            all_stations,
        ),
        _service(
            "REG-SVC-004",
            "svc-order-api",
            "Order acceptance API",
            "dc-east",
            "order-oncall",
            5,
            {
                "order_acceptance": {"weight": 1.0, "required": True},
                "transfer_dispatch": {"weight": 0.35, "required": False},
            },
            all_stations[:5],
        ),
        _service(
            "REG-SVC-005",
            "svc-dispatch",
            "Transfer dispatch",
            "dc-north",
            "dispatch-oncall",
            4,
            {
                "transfer_dispatch": {"weight": 1.0, "required": True},
            },
            all_stations[1:],
        ),
        _service(
            "REG-SVC-006",
            "svc-warehouse",
            "Warehouse receipt worker",
            "dc-west",
            "warehouse-oncall",
            3,
            {
                "transfer_dispatch": {"weight": 0.35, "required": False},
            },
            all_stations[2:],
        ),
        _service(
            "REG-SVC-007",
            "svc-legacy-probe",
            "Legacy station probe relay",
            "",
            "legacy-oncall",
            2,
            {"query": {"weight": 0.2, "required": False}},
            ["ST-006"],
        ),
        _service(
            "REG-SVC-008",
            "svc-catalog",
            "Duplicate catalog declaration",
            "dc-east",
            "catalog-backup",
            4,
            {"query": {"weight": 1.0, "required": True}},
            all_stations[:4],
        ),
    ]

    def edge(
        record_id: str,
        edge_id: str,
        source: str,
        target: str,
        capacity: int,
        load: int,
    ) -> dict[str, Any]:
        return {
            "record_id": record_id,
            "edge_id": edge_id,
            "from": source,
            "to": target,
            "capacity": capacity,
            "current_load": load,
        }

    edges = [
        edge("REG-EDGE-001", "edge-gateway-catalog", "svc-gateway", "svc-catalog", 1200, 720),
        edge("REG-EDGE-002", "edge-gateway-inventory", "svc-gateway", "svc-inventory", 1100, 680),
        edge("REG-EDGE-003", "edge-catalog-inventory", "svc-catalog", "svc-inventory", 800, 320),
        edge("REG-EDGE-004", "edge-catalog-order", "svc-catalog", "svc-order-api", 700, 350),
        edge("REG-EDGE-005", "edge-inventory-order", "svc-inventory", "svc-order-api", 450, 560),
        edge("REG-EDGE-006", "edge-inventory-dispatch", "svc-inventory", "svc-dispatch", 550, 410),
        edge("REG-EDGE-007", "edge-order-dispatch", "svc-order-api", "svc-dispatch", 650, 390),
        edge("REG-EDGE-008", "edge-dispatch-warehouse", "svc-dispatch", "svc-warehouse", 500, 310),
        edge("REG-EDGE-009", "edge-legacy-catalog", "svc-legacy-probe", "svc-catalog", 100, 20),
    ]

    rng = random.Random(SEED)
    service_centers = {
        "svc-gateway": 18.0,
        "svc-catalog": 44.0,
        "svc-inventory": 72.0,
        "svc-order-api": 58.0,
        "svc-dispatch": 81.0,
        "svc-warehouse": 96.0,
        "svc-legacy-probe": 130.0,
    }
    samples = []
    probe_number = 1
    for service_id, center in service_centers.items():
        for sample_index in range(24):
            latency = max(1.0, rng.gauss(center, center * 0.18))
            samples.append(
                {
                    "probe_id": f"PRB-{probe_number:04d}",
                    "service_id": service_id,
                    "dc": "dc-east" if service_id in {"svc-gateway", "svc-catalog", "svc-order-api"} else "dc-north",
                    "sample_index": sample_index,
                    "latency_ms": round(latency, 2),
                    "observed_at": BASE_TIME,
                }
            )
            probe_number += 1

    events = [
        {
            "event_id": "EVT-20261129-002",
            "record_id": "INC-002",
            "logical_time": 10,
            "kind": "failure",
            "target": {"type": "edge", "id": "edge-inventory-order"},
            "severity": 0.88,
            "sensitivity_threshold": 0.5,
            "capacity_loss_ratio": 0.9,
            "affected_requests": 220,
            "note": "Inventory-to-order link loses most capacity",
        },
        {
            "event_id": "EVT-20261129-001",
            "record_id": "INC-001",
            "logical_time": 10,
            "kind": "failure",
            "target": {"type": "service", "id": "svc-catalog"},
            "severity": 0.92,
            "sensitivity_threshold": 0.6,
            "capacity_loss_ratio": 0.0,
            "affected_requests": 480,
            "note": "Catalog node short timeout",
        },
        {
            "event_id": "EVT-20261129-003",
            "record_id": "INC-003",
            "logical_time": 20,
            "kind": "failure",
            "target": {"type": "service", "id": "svc-inventory"},
            "severity": 0.81,
            "sensitivity_threshold": 0.7,
            "capacity_loss_ratio": 0.0,
            "affected_requests": 360,
            "note": "Inventory pod is directly failed",
        },
        {
            "event_id": "EVT-20261129-005",
            "record_id": "INC-005",
            "logical_time": 30,
            "kind": "recovery",
            "target": {"type": "edge", "id": "edge-inventory-order"},
            "note": "Link capacity restored before inventory self-heals",
        },
        {
            "event_id": "EVT-20261129-004",
            "record_id": "INC-004",
            "logical_time": 30,
            "kind": "recovery",
            "target": {"type": "service", "id": "svc-catalog"},
            "note": "Catalog recovers first",
        },
        {
            "event_id": "EVT-20261129-006",
            "record_id": "INC-006",
            "logical_time": 40,
            "kind": "recovery",
            "target": {"type": "service", "id": "svc-inventory"},
            "note": "Inventory eventually recovers",
        },
        {
            "event_id": "EVT-20261129-007",
            "record_id": "INC-007",
            "logical_time": 45,
            "kind": "failure",
            "target": {"type": "service", "id": "svc-dispatch"},
            "severity": 0.77,
            "sensitivity_threshold": 0.55,
            "capacity_loss_ratio": 0.0,
            "affected_requests": 260,
            "note": "Dispatch worker failure",
        },
        {
            "event_id": "EVT-20261129-008",
            "record_id": "INC-008",
            "logical_time": 45,
            "kind": "failure",
            "target": {"type": "service", "id": "svc-order-api"},
            "severity": 0.95,
            "sensitivity_threshold": 0.65,
            "capacity_loss_ratio": 0.0,
            "affected_requests": 540,
            "note": "Order API failure overlaps dispatch failure",
        },
        {
            "event_id": "EVT-20261129-009",
            "record_id": "INC-009",
            "logical_time": 55,
            "kind": "recovery",
            "target": {"type": "service", "id": "svc-order-api"},
            "note": "Order API recovers while dispatch is still directly failed",
        },
        {
            "event_id": "EVT-20261129-010",
            "record_id": "INC-010",
            "logical_time": 58,
            "kind": "recovery",
            "target": {"type": "service", "id": "svc-dispatch"},
            "note": "Dispatch recovers after upstream",
        },
        {
            "event_id": "EVT-20261129-011",
            "record_id": "INC-011",
            "logical_time": 70,
            "kind": "failure",
            "target": {"type": "edge", "id": "edge-inventory-order"},
            "severity": 0.9,
            "sensitivity_threshold": 0.6,
            "capacity_loss_ratio": 0.55,
            "affected_requests": 310,
            "note": "Residual capacity loss blocks orders despite healthy inventory",
        },
        {
            "event_id": "EVT-20261129-012",
            "record_id": "INC-012",
            "logical_time": 75,
            "kind": "failure",
            "target": {"type": "service", "id": "svc-inventory"},
            "severity": 0.31,
            "sensitivity_threshold": 0.8,
            "capacity_loss_ratio": 0.0,
            "affected_requests": 50,
            "note": "Below-threshold probe noise must not change state",
        },
    ]

    policy = {
        "scenario_id": "spares-supply-20261129",
        "business_stages": ["query", "order_acceptance", "transfer_dispatch"],
        "latency_percentiles": [50, 95, 99],
        "rate_limit": {
            "incoming_capacity_ratio": 0.35,
            "description": "cap offered load on every incoming edge of the target",
        },
        "score_weights": {
            "affected_requests": 0.001,
            "downstream_blast_radius": 1.5,
            "propagation_depth": 2.0,
            "business_level": 1.0,
        },
    }

    return {
        "registry.json": {
            "scenario_id": "spares-supply-20261129",
            "name": "After-sales spare parts service chain",
            "services": services,
            "edges": edges,
        },
        "probes.json": {
            "scenario_id": "spares-supply-20261129",
            "percentile_levels": [50, 95, 99],
            "samples": samples,
        },
        "events.json": {
            "scenario_id": "spares-supply-20261129",
            "events": events,
        },
        "capacity_policy.json": policy,
    }


def write_scenario(output_dir: str | Path) -> None:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    documents = build_documents()
    for name, document in documents.items():
        with (directory / name).open("w", encoding="utf-8") as handle:
            json.dump(document, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
    with (directory / "_manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(
            {
                "seed": SEED,
                "generator": "tools/generate_scenario.py",
                "files": sorted(documents),
            },
            handle,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        handle.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="scenario/input")
    args = parser.parse_args()
    write_scenario(args.out)
    print(f"wrote fixed-seed scenario (seed={SEED}) to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
