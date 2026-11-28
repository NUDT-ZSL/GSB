"""Deterministic synthetic engineering-project generator."""

from __future__ import annotations

import random
from typing import Any

from .util import clean_number, clone, fingerprint


OFFICES = [
    {"id": "SO-CENTRAL", "name": "中心供电所"},
    {"id": "SO-EAST", "name": "东区供电所"},
    {"id": "SO-WEST", "name": "西区供电所"},
]

OPERATORS = [
    {"id": "CMCC", "name": "运营商-移动专线"},
    {"id": "CUCC", "name": "运营商-联通专线"},
    {"id": "CTCC", "name": "运营商-电信无线"},
]


def _sample(
    time_value: int,
    latency: float,
    loss: float,
    bandwidth: float,
    *,
    sample_id: str | None = None,
) -> dict[str, Any]:
    sample = {
        "time": time_value,
        "latency_ms": clean_number(latency),
        "loss_pct": clean_number(loss),
        "available_bandwidth_mbps": clean_number(bandwidth),
    }
    if sample_id is not None:
        sample["sample_id"] = sample_id
    return sample


def generate_project(
    seed: int = 42,
    *,
    site_count: int = 4,
    time_count: int = 12,
) -> dict[str, Any]:
    """Generate the same JSON object for the same parameters."""
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed must be an integer")
    if site_count < 2 or site_count > 20:
        raise ValueError("site_count must be between 2 and 20")
    if time_count < 6 or time_count > 500:
        raise ValueError("time_count must be between 6 and 500")

    rng = random.Random(seed)
    times = list(range(time_count))
    final_time = time_count - 1

    def event_pair(fault_ratio: float, recovery_ratio: float) -> tuple[int, int]:
        fault_time = min(final_time - 1, max(1, round(final_time * fault_ratio)))
        recovery_time = min(final_time, max(fault_time + 1, round(final_time * recovery_ratio)))
        if recovery_time <= fault_time:
            fault_time = max(0, final_time - 1)
            recovery_time = final_time
        return fault_time, recovery_time

    schedule = {
        ("P-01-1"): event_pair(4 / 11, 7 / 11),
        ("P-03-2"): event_pair(6 / 11, 8 / 11),
        ("P-04-1"): event_pair(8 / 11, 9 / 11),
        ("P-04-2"): event_pair(10 / 11, 1.0),
    }
    stations: list[dict[str, Any]] = [
        {
            "id": "ST-MASTER",
            "name": "计量主站",
            "kind": "master",
            "supply_office_id": "SO-CENTRAL",
            "devices": [
                {
                    "id": "MT-MASTER-01",
                    "name": "主站计量汇聚终端",
                    "device_type": "metering_terminal",
                }
            ],
        }
    ]
    paths: list[dict[str, Any]] = []
    flows: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    event_counter = 1

    path_specs = [
        {
            "suffix": "1",
            "operator": "CMCC",
            "access_type": "fiber",
            "first_hop": "FH-A",
            "capacity": 30.0,
            "base_latency": 12.0,
            "base_loss": 0.15,
        },
        {
            "suffix": "2",
            "operator": "CUCC",
            "access_type": "fiber",
            "first_hop": "FH-B",
            "capacity": 50.0,
            "base_latency": 21.0,
            "base_loss": 0.42,
        },
        {
            "suffix": "3",
            "operator": "CTCC",
            "access_type": "wireless",
            "first_hop": "FH-B",
            "capacity": 35.0,
            "base_latency": 31.0,
            "base_loss": 0.72,
        },
    ]

    for site_index in range(1, site_count + 1):
        site = f"{site_index:02d}"
        station_id = f"ST-{site}"
        office = OFFICES[(site_index - 1) % len(OFFICES)]
        station = {
            "id": station_id,
            "name": f"{site}号变电站",
            "kind": "metering_substation",
            "supply_office_id": office["id"],
            "devices": [
                {
                    "id": f"SM-{site}-01",
                    "name": f"{site}号站智能电表-01",
                    "device_type": "smart_meter",
                },
                {
                    "id": f"SM-{site}-02",
                    "name": f"{site}号站智能电表-02",
                    "device_type": "smart_meter",
                },
                {
                    "id": f"MT-{site}-01",
                    "name": f"{site}号站计量终端",
                    "device_type": "metering_terminal",
                },
            ],
        }
        stations.append(station)

        site_path_ids = []
        for spec_index, spec in enumerate(path_specs):
            path_id = f"P-{site}-{spec['suffix']}"
            site_path_ids.append(path_id)
            samples = []
            for time_value in times:
                latency = max(
                    1.0,
                    spec["base_latency"]
                    + rng.uniform(-1.8, 2.2)
                    + 0.22 * time_value,
                )
                loss = max(0.0, spec["base_loss"] + rng.uniform(-0.10, 0.24))
                bandwidth = max(
                    1.0,
                    spec["capacity"] - rng.uniform(0.0, 3.0),
                )

                if (
                    site_index == 1
                    and spec_index == 0
                    and schedule["P-01-1"][0]
                    <= time_value
                    < schedule["P-01-1"][1]
                ):
                    latency, loss, bandwidth = 180.0, 12.0, 0.0
                elif site_index == 2 and spec_index == 0 and 2 <= time_value <= 3:
                    latency, loss, bandwidth = 88.0, 1.9, 8.0
                elif (
                    site_index == 3
                    and spec_index == 1
                    and schedule["P-03-2"][0]
                    <= time_value
                    < schedule["P-03-2"][1]
                ):
                    latency, loss, bandwidth = 180.0, 10.0, 0.0
                elif (
                    site_index == 4
                    and spec_index == 0
                    and schedule["P-04-1"][0]
                    <= time_value
                    < schedule["P-04-1"][1]
                ):
                    latency, loss, bandwidth = 160.0, 8.0, 0.0
                elif (
                    site_index == 4
                    and spec_index == 1
                    and schedule["P-04-2"][0]
                    <= time_value
                    < schedule["P-04-2"][1]
                ):
                    latency, loss, bandwidth = 160.0, 8.0, 0.0
                elif site_index >= 5 and spec_index == 2 and time_value in (3, 4):
                    latency, loss, bandwidth = 95.0, 2.4, 5.0

                samples.append(
                    _sample(
                        time_value,
                        latency,
                        loss,
                        bandwidth,
                        sample_id=f"S-{path_id}-{time_value:02d}-A",
                    )
                )
                if time_value == 3 and spec_index == 0:
                    samples.append(
                        _sample(
                            time_value,
                            latency + 1.0,
                            loss + 0.1,
                            max(0.0, bandwidth - 0.8),
                            sample_id=f"S-{path_id}-03-B",
                        )
                    )

            paths.append(
                {
                    "id": path_id,
                    "endpoints": {
                        "source_station_id": station_id,
                        "destination_station_id": "ST-MASTER",
                    },
                    "operator": spec["operator"],
                    "access_type": spec["access_type"],
                    "first_hop": spec["first_hop"],
                    "capacity_mbps": spec["capacity"],
                    "health_thresholds": {
                        "max_latency_ms": 70.0,
                        "max_loss_pct": 1.5,
                        "min_bandwidth_mbps": 8.0,
                        "degraded_latency_ms": 105.0,
                        "degraded_loss_pct": 3.0,
                        "degraded_min_bandwidth_mbps": 4.0,
                    },
                    "samples": samples,
                }
            )

        flow_specs = [
            {
                "suffix": "1",
                "flow_type": "control_command",
                "priority": 1,
                "bandwidth": 8.0,
                "max_latency": 70.0,
                "start": 0,
                "device": f"MT-{site}-01",
                "service": "remote_control",
            },
            {
                "suffix": "2",
                "flow_type": "metering_uplink",
                "priority": 2,
                "bandwidth": 14.0,
                "max_latency": 100.0,
                "start": 1,
                "device": f"SM-{site}-01",
                "service": "metering_data",
            },
            {
                "suffix": "3",
                "flow_type": "firmware_upgrade",
                "priority": 3,
                "bandwidth": 20.0,
                "max_latency": 180.0,
                "start": 2,
                "device": f"MT-{site}-01",
                "service": "firmware_upgrade",
            },
        ]
        for flow_spec in flow_specs:
            flow_id = f"F-{site}-{flow_spec['suffix']}"
            flows.append(
                {
                    "id": flow_id,
                    "five_tuple": {
                        "source_station_id": station_id,
                        "source_device_id": flow_spec["device"],
                        "destination_station_id": "ST-MASTER",
                        "destination_device_id": "MT-MASTER-01",
                        "service": flow_spec["service"],
                        "transport": "ipsec",
                    },
                    "flow_type": flow_spec["flow_type"],
                    "priority": flow_spec["priority"],
                    "bandwidth_mbps": flow_spec["bandwidth"],
                    "max_latency_ms": flow_spec["max_latency"],
                    "start_time": flow_spec["start"],
                    "end_time": final_time,
                    "candidate_path_ids": site_path_ids,
                }
            )

    existing_path_ids = {path["id"] for path in paths}
    fault_plan = {
        1: [("P-01-1", *schedule["P-01-1"], "光纤专线中断")],
        3: [("P-03-2", *schedule["P-03-2"], "承载链路检修中断")],
        4: [
            ("P-04-1", *schedule["P-04-1"], "主用链路故障"),
            ("P-04-2", *schedule["P-04-2"], "备用链路故障"),
        ],
    }
    for site_index in sorted(fault_plan):
        for path_id, fault_time, recovery_time, reason in fault_plan[site_index]:
            if path_id not in existing_path_ids:
                continue
            events.append(
                {
                    "id": f"EV-{event_counter:03d}",
                    "time": fault_time,
                    "type": "link_fault",
                    "path_id": path_id,
                    "reason": reason,
                }
            )
            event_counter += 1
            events.append(
                {
                    "id": f"EV-{event_counter:03d}",
                    "time": recovery_time,
                    "type": "link_recovery",
                    "path_id": path_id,
                    "reason": reason + "恢复",
                }
            )
            event_counter += 1

    project = {
        "schema_version": "1.0",
        "meta": {
            "generator": "grid_comm_planner.generator.generate_project",
            "seed": seed,
            "parameters": {
                "seed": seed,
                "site_count": site_count,
                "time_count": time_count,
            },
        },
        "supply_offices": clone(OFFICES),
        "operators": clone(OPERATORS),
        "stations": stations,
        "paths": paths,
        "business_flows": flows,
        "events": events,
        "policy": {
            "score_weights": {
                "latency": 0.50,
                "loss": 0.30,
                "bandwidth": 0.20,
            },
            "backup_rule": {"mode": "strict", "require_first_hop_disjoint": True},
            "stability_window": 3,
            "flap_switch_threshold": 2,
            "failback_enabled": True,
            "failback_stable_ticks": 1,
            "balance_weight": 0.08,
            "sla_tick_seconds": 1,
        },
        "simulation": {"times": times},
    }
    project["meta"]["content_sha256"] = fingerprint(project)
    return project
