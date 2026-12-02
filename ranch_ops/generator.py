"""Deterministic ranch fixture generator.

The generated data deliberately contains three kinds of failures:

* network jitter/degradation on barn B01,
* a complete link outage on barn B02,
* an identity-reader outage on barn B03,
* malformed or contradictory identity data on barns B03/B04.

It also adds registration conflicts that are unrelated to the main incidents
so callers can verify that bad topology rows do not spread impact.
"""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from .config import (
    DEFAULT_SEED,
    GENERATOR_VERSION,
    PROBE_INTERVAL_TICKS,
    TIMELINE_END_TICK,
)
from .util import atomic_write_text, jsonl_bytes, stable_json


def _barn_rows() -> list[dict[str, Any]]:
    return [
        {"barn_id": "B01", "name": "东一舍", "zone": "EAST"},
        {"barn_id": "B02", "name": "东二舍", "zone": "EAST"},
        {"barn_id": "B03", "name": "西一舍", "zone": "WEST"},
        {"barn_id": "B04", "name": "西二舍", "zone": "WEST"},
    ]


def _device_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for number in range(1, 5):
        barn_id = f"B{number:02d}"
        link_id = f"L-{barn_id}"
        for prefix, device_type in (
            ("RDR", "identity_reader"),
            ("FDR", "feeder"),
            ("GW", "gateway"),
            ("EDGE", "edge_switch"),
        ):
            rows.append(
                {
                    "device_id": f"{prefix}-{barn_id}",
                    "device_type": device_type,
                    "barn_id": barn_id,
                    "link_id": link_id,
                    "status": "registered",
                }
            )

    # Registration conflicts: these rows are retained for audit but never used
    # to derive cross-barn impact.
    rows.extend(
        [
            {
                "device_id": "RDR-X01",
                "device_type": "identity_reader",
                "barn_id": "B01",
                "link_id": "L-B02",
                "status": "registered",
            },
            {
                "device_id": "DEV-ORPHAN-01",
                "device_type": "feeder",
                "barn_id": "B02",
                "link_id": "L-MISSING",
                "status": "registered",
            },
            {
                "device_id": "DEV-NO-BARN",
                "device_type": "edge_switch",
                "barn_id": "B99",
                "link_id": "L-B04",
                "status": "registered",
            },
        ]
    )
    return rows


def _link_rows() -> list[dict[str, Any]]:
    rows = []
    for number in range(1, 5):
        barn_id = f"B{number:02d}"
        rows.append(
            {
                "link_id": f"L-{barn_id}",
                "barn_id": barn_id,
                "upstream_device_id": f"EDGE-{barn_id}",
                "downstream_device_id": f"GW-{barn_id}",
                "capacity_mbps": 100,
            }
        )
    rows.append(
        {
            "link_id": "L-BROKEN",
            "barn_id": "B02",
            "upstream_device_id": "EDGE-MISSING",
            "downstream_device_id": "GW-B02",
            "capacity_mbps": 100,
        }
    )
    return rows


def _individual_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for barn_number in range(1, 5):
        barn_id = f"B{barn_number:02d}"
        batch_id = f"FB-{barn_id}-01"
        for animal_number in range(1, 4):
            rows.append(
                {
                    "individual_id": f"C-{barn_id}-{animal_number:03d}",
                    "barn_id": barn_id,
                    "reader_device_id": f"RDR-{barn_id}",
                    "feeder_device_id": f"FDR-{barn_id}",
                    "link_id": f"L-{barn_id}",
                    "feed_batch_id": batch_id,
                }
            )
    rows.extend(
        [
            {
                "individual_id": "C-X-001",
                "barn_id": "B01",
                "reader_device_id": "RDR-B02",
                "feeder_device_id": "FDR-B02",
                "link_id": "L-B02",
                "feed_batch_id": "FB-X-001",
            },
            {
                "individual_id": "C-X-MISSING",
                "barn_id": "B04",
                "reader_device_id": "RDR-NOT-FOUND",
                "feeder_device_id": "FDR-B04",
                "link_id": "L-B04",
                "feed_batch_id": "FB-B04-01",
            },
        ]
    )
    return rows


def _batch_rows() -> list[dict[str, Any]]:
    rows = [
        {
            "batch_id": f"FB-B{number:02d}-01",
            "barn_id": f"B{number:02d}",
            "scheduled_start": 30 + (number - 1) * 15,
            "individual_ids": [
                f"C-B{number:02d}-{animal:03d}" for animal in range(1, 4)
            ],
        }
        for number in range(1, 5)
    ]
    rows.extend(
        [
            {
                "batch_id": "FB-X-001",
                "barn_id": "B02",
                "scheduled_start": 180,
                "individual_ids": ["C-X-001"],
            },
            {
                "batch_id": "FB-X-MISSING",
                "barn_id": "B03",
                "scheduled_start": 200,
                "individual_ids": ["C-NOT-FOUND"],
            },
        ]
    )
    return rows


def build_topology() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "generator_version": GENERATOR_VERSION,
        "logical_clock_unit": "tick",
        "tick_minutes": 1,
        "barns": _barn_rows(),
        "devices": _device_rows(),
        "links": _link_rows(),
        "individuals": _individual_rows(),
        "feed_batches": _batch_rows(),
    }


def _event_plan() -> list[dict[str, Any]]:
    return [
        {
            "event_id": "EVT-B01-001",
            "individual_id": "C-B01-001",
            "barn_id": "B01",
            "batch_id": "FB-B01-01",
            "planned_at": 28,
            "started_at": 30,
            "ended_at": 33,
            "identity_at": 25,
            "scenario": "normal",
        },
        {
            "event_id": "EVT-B02-001",
            "individual_id": "C-B02-001",
            "barn_id": "B02",
            "batch_id": "FB-B02-01",
            "planned_at": 43,
            "started_at": 45,
            "ended_at": 48,
            "identity_at": 41,
            "scenario": "normal",
        },
        {
            "event_id": "EVT-B03-001",
            "individual_id": "C-B03-001",
            "barn_id": "B03",
            "batch_id": "FB-B03-01",
            "planned_at": 58,
            "started_at": 60,
            "ended_at": 63,
            "identity_at": 56,
            "scenario": "normal",
        },
        {
            "event_id": "EVT-B04-001",
            "individual_id": "C-B04-001",
            "barn_id": "B04",
            "batch_id": "FB-B04-01",
            "planned_at": 73,
            "started_at": 75,
            "ended_at": 78,
            "identity_at": 71,
            "scenario": "normal",
        },
        {
            "event_id": "EVT-B01-002",
            "individual_id": "C-B01-002",
            "barn_id": "B01",
            "batch_id": "FB-B01-01",
            "planned_at": 92,
            "started_at": 95,
            "ended_at": 99,
            "identity_at": 90,
            "scenario": "network_jitter",
        },
        {
            "event_id": "EVT-B02-002",
            "individual_id": "C-B02-002",
            "barn_id": "B02",
            "batch_id": "FB-B02-01",
            "planned_at": 137,
            "started_at": 140,
            "ended_at": 145,
            "identity_at": 135,
            "scenario": "network_outage",
        },
        {
            "event_id": "EVT-B03-002",
            "individual_id": "C-B03-002",
            "barn_id": "B03",
            "batch_id": "FB-B03-01",
            "planned_at": 152,
            "started_at": 155,
            "ended_at": 160,
            "identity_at": None,
            "scenario": "reader_offline",
        },
        {
            "event_id": "EVT-B04-002",
            "individual_id": "C-B04-002",
            "barn_id": "B04",
            "batch_id": "FB-B04-01",
            "planned_at": 172,
            "started_at": 175,
            "ended_at": 179,
            "identity_at": 174,
            "scenario": "identity_barn_conflict",
        },
        {
            "event_id": "EVT-B04-003",
            "individual_id": "C-B04-003",
            "barn_id": "B04",
            "batch_id": "FB-B04-01",
            "planned_at": 187,
            "started_at": 190,
            "ended_at": 194,
            "identity_at": 186,
            "scenario": "normal",
        },
        {
            "event_id": "EVT-B01-003",
            "individual_id": "C-B01-003",
            "barn_id": "B01",
            "batch_id": "FB-B01-01",
            "planned_at": 202,
            "started_at": 205,
            "ended_at": 209,
            "identity_at": 201,
            "scenario": "identity_missing_field",
        },
        {
            "event_id": "EVT-B04-004",
            "individual_id": "C-B04-003",
            "barn_id": "B04",
            "batch_id": "FB-B04-01",
            "planned_at": 218,
            "started_at": 220,
            "ended_at": 224,
            "identity_at": 222,
            "scenario": "identity_time_order",
        },
        {
            "event_id": "EVT-BAD-001",
            "individual_id": "C-B04-001",
            "barn_id": None,
            "batch_id": "FB-B04-01",
            "planned_at": 227,
            "started_at": 230,
            "ended_at": 234,
            "identity_at": None,
            "scenario": "missing_event_barn",
        },
    ]


def build_samples(seed: int = DEFAULT_SEED) -> dict[str, list[dict[str, Any]]]:
    rng = random.Random(seed)
    topology = build_topology()
    individual_by_id = {
        row["individual_id"]: row for row in topology["individuals"]
    }
    plan = _event_plan()
    identities: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    identity_number = 0

    for item in plan:
        scenario = item["scenario"]
        individual = individual_by_id[item["individual_id"]]
        event_number = len(events) + 1
        events.append(
            {
                "event_id": item["event_id"],
                "record_seq": event_number,
                "individual_id": item["individual_id"],
                "barn_id": item["barn_id"],
                "feed_batch_id": item["batch_id"],
                "planned_at": item["planned_at"],
                "started_at": item["started_at"],
                "ended_at": item["ended_at"],
                "reader_device_id": individual["reader_device_id"],
                "feeder_device_id": individual["feeder_device_id"],
                "link_id": individual["link_id"],
                "event_status": "completed",
            }
        )
        if item["identity_at"] is None:
            continue

        identity_number += 1
        identity_barn = item["barn_id"]
        reader_device_id = individual["reader_device_id"]
        confidence = round(0.92 + rng.random() * 0.06, 3)
        if scenario == "identity_barn_conflict":
            identity_barn = "B03"
            confidence = 0.61
        elif scenario == "identity_missing_field":
            reader_device_id = None
            confidence = 0.88
        elif scenario == "identity_time_order":
            confidence = 0.79

        identity = {
            "record_id": f"IDR-{identity_number:04d}",
            "individual_id": item["individual_id"],
            "barn_id": identity_barn,
            "recognized_at": item["identity_at"],
            "reader_device_id": reader_device_id,
            "feed_batch_id": item["batch_id"],
            "confidence": confidence,
            "source": "rfid_gate",
        }
        if reader_device_id is None:
            # Missing required field is represented by absence, not an empty
            # placeholder, so the original-input defect remains visible.
            del identity["reader_device_id"]
        identities.append(identity)

    probe_rows: list[dict[str, Any]] = []
    for barn_number in range(1, 5):
        barn_id = f"B{barn_number:02d}"
        link_id = f"L-{barn_id}"
        for tick in range(0, TIMELINE_END_TICK + 1, PROBE_INTERVAL_TICKS):
            bucket_index = tick // PROBE_INTERVAL_TICKS
            sample_count = 3 if bucket_index % 3 == 0 else 2
            for sequence in range(1, sample_count + 1):
                failed = False
                rtt_ms: float | None
                bandwidth_mbps: float
                loss_pct = 0.0

                if barn_id == "B01" and 80 <= tick <= 100:
                    # Sustained high latency and partial loss. One sample in
                    # every other bucket fails, keeping loss at/above 25%.
                    if bucket_index % 2 == 0 and sequence == 1:
                        failed = True
                    elif sequence == 2 and bucket_index % 5 == 0:
                        failed = True
                    if failed:
                        rtt_ms = None
                        bandwidth_mbps = 0.0
                        loss_pct = 100.0
                    else:
                        rtt_ms = round(205.0 + rng.random() * 70.0, 3)
                        bandwidth_mbps = round(3.2 + rng.random() * 4.2, 3)
                        loss_pct = 33.0
                elif barn_id == "B02" and 120 <= tick <= 150:
                    failed = True
                    rtt_ms = None
                    bandwidth_mbps = 0.0
                    loss_pct = 100.0
                else:
                    rtt_ms = round(20.0 + rng.random() * 25.0, 3)
                    bandwidth_mbps = round(55.0 + rng.random() * 30.0, 3)

                probe_rows.append(
                    {
                        "sample_id": f"S-{link_id}-{tick:04d}-{sequence}",
                        "link_id": link_id,
                        "logical_time": tick,
                        "rtt_ms": rtt_ms,
                        "packet_loss_pct": loss_pct,
                        "bandwidth_mbps": bandwidth_mbps,
                        "success": 0 if failed else 1,
                    }
                )

    heartbeat_rows: list[dict[str, Any]] = []
    heartbeat_number = 0
    healthy_devices = sorted(
        row["device_id"]
        for row in topology["devices"]
        if row["barn_id"] in {"B01", "B02", "B03", "B04"}
        and row["link_id"].startswith("L-B")
        and row["device_id"].split("-")[-1] in {"B01", "B02", "B03", "B04"}
        and "X" not in row["device_id"]
        and row["device_id"] not in {"DEV-ORPHAN-01", "DEV-NO-BARN"}
    )
    for tick in range(0, TIMELINE_END_TICK + 1, PROBE_INTERVAL_TICKS):
        for device_id in healthy_devices:
            if device_id.endswith(("B01", "B02", "B03", "B04")):
                device_barn = device_id[-3:]
            else:
                device_barn = ""
            if device_id == "RDR-B03" and tick >= 125:
                continue
            if device_barn == "B02" and 125 <= tick <= 150:
                continue
            heartbeat_number += 1
            heartbeat_rows.append(
                {
                    "heartbeat_id": f"HB-{heartbeat_number:05d}",
                    "device_id": device_id,
                    "logical_time": tick,
                    "status": "online",
                }
            )

    return {
        "identity_records": identities,
        "feeding_events": events,
        "probe_samples": probe_rows,
        "device_heartbeats": heartbeat_rows,
    }


def write_workspace(
    topology_path: str | Path,
    samples_dir: str | Path,
    seed: int = DEFAULT_SEED,
    *,
    write_topology: bool = True,
    write_samples: bool = True,
) -> dict[str, Any]:
    topology_path = Path(topology_path)
    samples_dir = Path(samples_dir)
    samples_dir.mkdir(parents=True, exist_ok=True)
    topology = build_topology()
    samples = build_samples(seed)
    if write_topology:
        atomic_write_text(topology_path, stable_json(topology) + "\n")
    if write_samples:
        for name, rows in samples.items():
            atomic_write_text(
                samples_dir / f"{name}.jsonl",
                jsonl_bytes(rows).decode(),
            )
    return {
        "topology": str(topology_path),
        "samples_dir": str(samples_dir),
        "seed": seed,
        "counts": {name: len(rows) for name, rows in samples.items()},
    }
