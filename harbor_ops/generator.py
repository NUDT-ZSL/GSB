from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "1.0"
POLICY_VERSION = "berth-replay-v1"


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _fingerprint(project: dict[str, Any]) -> str:
    core = {key: value for key, value in project.items() if key != "fingerprint"}
    return "sha256:" + hashlib.sha256(_canonical(core)).hexdigest()


def _add_link(
    links: list[dict[str, Any]],
    link_id: str,
    a_node_id: str,
    a_port: str,
    b_node_id: str,
    b_port: str,
    *,
    medium: str,
    bandwidth_mbps: int,
    propagation_ms: float,
    base_queue_ms: float,
    queue_per_mb_ms: float,
) -> None:
    links.append(
        {
            "link_id": link_id,
            "segment_id": "SEG-" + link_id.removeprefix("LNK-"),
            "a_node_id": a_node_id,
            "a_port": a_port,
            "b_node_id": b_node_id,
            "b_port": b_port,
            "medium": medium,
            "bandwidth_mbps": bandwidth_mbps,
            "propagation_ms": propagation_ms,
            "base_queue_ms": base_queue_ms,
            "queue_per_mb_ms": queue_per_mb_ms,
        }
    )


def build_project(seed: int = 20261130) -> dict[str, Any]:
    """Build a deterministic project containing the requested boundary cases."""

    rng = random.Random(seed)
    areas = [
        {"area_id": "BA01", "name": "一号泊位作业区", "berth": "B01"},
        {"area_id": "BA02", "name": "二号泊位作业区", "berth": "B02"},
    ]

    devices = [
        {
            "device_id": "AP-BA01-01",
            "kind": "wireless_access_point",
            "area_id": "BA01",
        },
        {
            "device_id": "AP-BA01-02",
            "kind": "wireless_access_point",
            "area_id": "BA01",
        },
        {"device_id": "SW-BA01", "kind": "switch", "area_id": "BA01"},
        {
            "device_id": "AP-BA02-01",
            "kind": "wireless_access_point",
            "area_id": "BA02",
        },
        {
            "device_id": "AP-BA02-02",
            "kind": "wireless_access_point",
            "area_id": "BA02",
        },
        {"device_id": "SW-BA02", "kind": "switch", "area_id": "BA02"},
        {"device_id": "GW-CORE", "kind": "router", "area_id": None},
        {
            "device_id": "DST-TOS-01",
            "kind": "dispatch_server",
            "area_id": None,
        },
        {
            "device_id": "DST-ERP-01",
            "kind": "dispatch_server",
            "area_id": None,
        },
    ]

    links: list[dict[str, Any]] = []
    terminal_specs = [
        ("QC-BA01-01", "岸桥", "BA01", "10.42.10.21", "255.255.255.0", "10.42.10.1", "AP-BA01-01"),
        ("QC-BA01-02", "岸桥", "BA01", "10.42.10.21", "255.255.255.0", "10.42.10.1", "AP-BA01-01"),
        ("QC-BA01-03", "岸桥", "BA01", "10.42.10.23", "255.255.255.0", "10.42.10.1", "AP-BA01-02"),
        ("QC-BA01-04", "岸桥", "BA01", "10.42.10.24", "255.255.255.0", "10.42.10.1", "AP-BA01-02"),
        ("QC-BA01-05", "岸桥", "BA01", "10.42.10.25", "255.255.255.0", "10.42.10.1", "AP-BA01-01"),
        ("QC-BA01-06", "岸桥", "BA01", "10.42.10.26", "255.255.255.0", "10.42.10.1", "AP-BA01-02"),
        ("RTG-BA02-01", "场桥", "BA02", "10.42.20.21", "255.255.255.0", "10.42.20.1", "AP-BA02-01"),
        ("RTG-BA02-02", "场桥", "BA02", "10.42.20.22", "255.0.255.0", "10.42.20.1", "AP-BA02-01"),
        ("RTG-BA02-03", "场桥", "BA02", "10.42.20.23", "255.255.255.0", "10.42.20.250", "AP-BA02-02"),
        ("RTG-BA02-04", "场桥", "BA02", "10.42.20.24", "255.255.255.0", "10.42.20.1", "AP-BA02-02"),
        ("RTG-BA02-05", "场桥", "BA02", "10.42.20.25", "255.255.255.0", "10.42.20.1", "AP-BA02-01"),
        ("RTG-BA02-06", "场桥", "BA02", "10.42.20.26", "255.255.255.0", "10.42.20.1", "AP-BA02-02"),
    ]
    terminals: list[dict[str, Any]] = []
    for index, (
        terminal_id,
        terminal_type,
        area_id,
        static_ip,
        mask,
        gateway,
        access_device,
    ) in enumerate(terminal_specs, start=1):
        access_link_id = f"LNK-{terminal_id}-{access_device}"
        terminal = {
            "terminal_id": terminal_id,
            "terminal_type": terminal_type,
            "area_id": area_id,
            "static_ip": static_ip,
            "mask": mask,
            "default_gateway": gateway,
            "access_device_id": access_device,
            "access_port": "Gi0/1",
            "access_link_id": access_link_id,
        }
        terminals.append(terminal)
        _add_link(
            links,
            access_link_id,
            terminal_id,
            "eth0",
            access_device,
            f"Gi0/{index}",
            medium="wireless" if terminal_type == "场桥" else "wired",
            bandwidth_mbps=300 if terminal_type == "岸桥" else 180,
            propagation_ms=round(0.08 + rng.random() * 0.02, 3),
            base_queue_ms=round(0.35 + rng.random() * 0.05, 3),
            queue_per_mb_ms=0.45,
        )

    for area, ap_number in (("BA01", "01"), ("BA01", "02"), ("BA02", "01"), ("BA02", "02")):
        _add_link(
            links,
            f"LNK-{area}-AP{ap_number}-SW",
            f"AP-{area}-{ap_number}",
            "Gi0/24",
            f"SW-{area}",
            f"Gi0/{int(ap_number):02d}",
            medium="wired",
            bandwidth_mbps=1000,
            propagation_ms=round(0.10 + rng.random() * 0.03, 3),
            base_queue_ms=round(0.18 + rng.random() * 0.05, 3),
            queue_per_mb_ms=0.22,
        )

    _add_link(
        links,
        "LNK-BA01-SW-GW",
        "SW-BA01",
        "Gi0/48",
        "GW-CORE",
        "Gi0/1",
        medium="fiber",
        bandwidth_mbps=10000,
        propagation_ms=0.05,
        base_queue_ms=0.08,
        queue_per_mb_ms=0.04,
    )
    _add_link(
        links,
        "LNK-BA02-SW-GW",
        "SW-BA02",
        "Gi0/48",
        "GW-CORE",
        "Gi0/2",
        medium="fiber",
        bandwidth_mbps=10000,
        propagation_ms=0.05,
        base_queue_ms=0.08,
        queue_per_mb_ms=0.04,
    )
    _add_link(
        links,
        "LNK-GW-TOS",
        "GW-CORE",
        "Gi0/10",
        "DST-TOS-01",
        "eth0",
        medium="fiber",
        bandwidth_mbps=1000,
        propagation_ms=0.12,
        base_queue_ms=0.24,
        queue_per_mb_ms=0.25,
    )
    _add_link(
        links,
        "LNK-GW-ERP",
        "GW-CORE",
        "Gi0/11",
        "DST-ERP-01",
        "eth0",
        medium="fiber",
        bandwidth_mbps=1000,
        propagation_ms=0.13,
        base_queue_ms=0.26,
        queue_per_mb_ms=0.25,
    )

    subnets = [
        {
            "subnet_id": "SUB-BA01-ACCESS",
            "area_id": "BA01",
            "role": "terminal_access",
            "cidr": "10.42.10.0/24",
            "gateway": "10.42.10.1",
            "next_hop": "10.42.10.1",
            "egress_link_id": "LNK-BA01-SW-GW",
            "endpoint_node_id": "GW-CORE",
        },
        {
            "subnet_id": "SUB-BA02-ACCESS",
            "area_id": "BA02",
            "role": "terminal_access",
            "cidr": "10.42.20.0/24",
            "gateway": "10.42.20.1",
            "next_hop": "10.42.20.1",
            "egress_link_id": "LNK-BA02-SW-GW",
            "endpoint_node_id": "GW-CORE",
        },
        {
            "subnet_id": "SUB-BA-SUMMARY",
            "area_id": None,
            "role": "summary_route",
            "cidr": "10.42.0.0/16",
            "gateway": "10.42.0.1",
            "next_hop": "10.42.0.1",
            "egress_link_id": "LNK-BA01-SW-GW",
            "endpoint_node_id": "GW-CORE",
        },
        {
            "subnet_id": "SUB-TOS-APP",
            "area_id": None,
            "role": "server",
            "cidr": "10.50.1.0/24",
            "gateway": "10.50.1.1",
            "next_hop": "10.50.1.1",
            "egress_link_id": "LNK-GW-TOS",
            "endpoint_node_id": "DST-TOS-01",
        },
        {
            "subnet_id": "SUB-TOS-APP-STALE",
            "area_id": None,
            "role": "stale_more_specific_route",
            "cidr": "10.50.1.64/26",
            "gateway": "10.50.1.254",
            "next_hop": "10.50.1.254",
            "egress_link_id": "LNK-GW-ERP",
            "endpoint_node_id": "DST-ERP-01",
        },
        {
            "subnet_id": "SUB-ERP-APP",
            "area_id": None,
            "role": "server",
            "cidr": "10.60.1.0/24",
            "gateway": "10.60.1.1",
            "next_hop": "10.60.1.1",
            "egress_link_id": "LNK-GW-ERP",
            "endpoint_node_id": "DST-ERP-01",
        },
        {
            "subnet_id": "SUB-ERP-LEGACY",
            "area_id": None,
            "role": "broken_reference",
            "cidr": "10.60.2.0/24",
            "gateway": "10.60.2.1",
            "next_hop": "10.60.2.1",
            "egress_link_id": "LNK-GW-ERP-MISSING",
            "endpoint_node_id": "DST-ERP-01",
        },
    ]

    service_profiles = [
        {
            "profile_id": "LOAD_DISPATCH",
            "name": "装卸指令",
            "deadline_ms": 3.2,
        },
        {
            "profile_id": "BERTH_CONTROL",
            "name": "靠泊指令",
            "deadline_ms": 6.5,
        },
    ]

    valid_terminal_ids = [
        "QC-BA01-01",
        "QC-BA01-03",
        "QC-BA01-04",
        "QC-BA01-05",
        "QC-BA01-06",
        "RTG-BA02-01",
        "RTG-BA02-04",
        "RTG-BA02-05",
        "RTG-BA02-06",
    ]
    requests: list[dict[str, Any]] = []
    request_number = 0

    def add_request(
        terminal_id: str,
        area_id: str,
        submitted_ms: int,
        profile_id: str,
        destination_subnet_id: str,
        destination_ip: str,
        request_kb: int,
        response_kb: int,
        *,
        request_id: str | None = None,
    ) -> None:
        nonlocal request_number
        request_number += 1
        requests.append(
            {
                "request_id": request_id or f"REQ-{request_number:03d}",
                "request_sequence": request_number,
                "response_sequence": request_number,
                "area_id": area_id,
                "terminal_id": terminal_id,
                "service_profile_id": profile_id,
                "destination_subnet_id": destination_subnet_id,
                "destination_ip": destination_ip,
                "submitted_ms": submitted_ms,
                "request_kb": request_kb,
                "response_kb": response_kb,
            }
        )

    for offset, terminal_id in enumerate(valid_terminal_ids):
        area_id = "BA01" if terminal_id.startswith("QC-") else "BA02"
        for wave, base_ms in enumerate((8000, 66000, 79000, 84500)):
            profile_id = "LOAD_DISPATCH" if (offset + wave) % 2 == 0 else "BERTH_CONTROL"
            if (offset + wave) % 3 == 0:
                destination_subnet = "SUB-ERP-APP"
                destination_ip = "10.60.1.10"
            else:
                destination_subnet = "SUB-TOS-APP"
                destination_ip = "10.50.1.10"
            add_request(
                terminal_id,
                area_id,
                base_ms + offset * 450 + wave * 130,
                profile_id,
                destination_subnet,
                destination_ip,
                24 + (offset % 3) * 8,
                8 + (wave % 2) * 4,
            )

    add_request(
        "QC-BA01-02",
        "BA01",
        70000,
        "LOAD_DISPATCH",
        "SUB-TOS-APP",
        "10.50.1.10",
        32,
        8,
    )
    add_request(
        "RTG-BA02-02",
        "BA02",
        71000,
        "BERTH_CONTROL",
        "SUB-TOS-APP",
        "10.50.1.10",
        32,
        8,
    )
    add_request(
        "RTG-BA02-03",
        "BA02",
        72000,
        "LOAD_DISPATCH",
        "SUB-ERP-APP",
        "10.60.1.10",
        32,
        8,
    )
    add_request(
        "QC-BA01-04",
        "BA01",
        73000,
        "LOAD_DISPATCH",
        "SUB-TOS-DECOMMISSIONED",
        "10.50.1.60",
        32,
        8,
        request_id="REQ-MISSING-SUBNET",
    )
    add_request(
        "QC-BA01-05",
        "BA01",
        74000,
        "LOAD_DISPATCH",
        "SUB-ERP-LEGACY",
        "10.60.2.10",
        32,
        8,
        request_id="REQ-MISSING-LINK",
    )
    add_request(
        "QC-BA01-06",
        "BA01",
        75000,
        "BERTH_CONTROL",
        "SUB-TOS-APP",
        "10.50.1.70",
        48,
        16,
        request_id="REQ-WRONG-NEXTHOP",
    )
    add_request(
        "TERMINAL-NOT-FOUND",
        "BA01",
        76000,
        "LOAD_DISPATCH",
        "SUB-TOS-APP",
        "10.50.1.10",
        32,
        8,
        request_id="REQ-MISSING-TERMINAL",
    )

    events = [
        {
            "event_id": "EV-LINK-DOWN-BA01-AP01",
            "at_ms": 64500,
            "kind": "link_down",
            "target_id": "LNK-BA01-AP01-SW",
            "description": "一号泊位 AP01 上联中断",
        },
        {
            "event_id": "EV-LINK-UP-BA01-AP01",
            "at_ms": 76500,
            "kind": "link_up",
            "target_id": "LNK-BA01-AP01-SW",
            "description": "一号泊位 AP01 上联恢复",
        },
        {
            "event_id": "EV-REBOOT-SW-BA02",
            "at_ms": 70500,
            "kind": "device_reboot",
            "target_id": "SW-BA02",
            "duration_ms": 9000,
            "description": "二号泊位汇聚交换机远端重启",
        },
        {
            "event_id": "EV-LINK-DOWN-GW-ERP",
            "at_ms": 82000,
            "kind": "link_down",
            "target_id": "LNK-GW-ERP",
            "description": "ERP 应答链段中断",
        },
        {
            "event_id": "EV-LINK-UP-GW-ERP",
            "at_ms": 87000,
            "kind": "link_up",
            "target_id": "LNK-GW-ERP",
            "description": "ERP 应答链段恢复",
        },
    ]

    project: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "project_id": f"BERTH-SEED-{seed}",
        "seed": seed,
        "policy_version": POLICY_VERSION,
        "units": {
            "time": "milliseconds",
            "bandwidth": "Mbps",
            "payload": "KiB",
        },
        "timing_policy": {
            "queue_slot_ms": 1000,
            "queue_window_ms": 750,
            "queue_scope": "same link, same 1s logical slot, at most 750ms before request",
            "latency_round_digits": 3,
        },
        "scenario_tags": [
            "duplicate_static_ip",
            "invalid_noncontiguous_mask",
            "gateway_next_hop_mismatch",
            "wrong_longest_prefix_next_hop",
            "missing_subnet_reference",
            "missing_link_reference",
            "device_reboot",
            "link_down_and_recovery",
        ],
        "areas": areas,
        "service_profiles": service_profiles,
        "subnets": subnets,
        "devices": devices,
        "terminals": terminals,
        "links": links,
        "requests": requests,
        "events": events,
    }
    project["fingerprint"] = _fingerprint(project)
    return project


def dump_project(project: dict[str, Any]) -> str:
    return (
        json.dumps(project, ensure_ascii=False, indent=2, sort_keys=True)
        + "\n"
    )


def write_project(path: str | Path, seed: int = 20261130) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(dump_project(build_project(seed)), encoding="utf-8")
    return destination
