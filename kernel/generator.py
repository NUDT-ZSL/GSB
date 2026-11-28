"""Deterministic local sample generator.

The generator never reads from real instruments, external databases, or online
services.  Every value is derived from the requested integer seed and the event
label, so two invocations with the same seed produce byte-identical JSON.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .models import Event
from .topology import topology_from_dict


VARIANTS = {"clean", "type_conflict", "topology_break"}


def _jitter(seed: int, label: str, amplitude: float, *, integer: bool = False) -> float:
    rng = random.Random(f"{seed}:{label}")
    value = rng.uniform(-amplitude, amplitude)
    if integer:
        return int(round(value))
    return value


def _instruments() -> list[dict[str, str]]:
    return [
        {
            "instrument_id": "INS-A1-01",
            "lab_id": "LAB-A",
            "group_id": "GRP-A1",
            "gateway_id": "GW-A1",
        },
        {
            "instrument_id": "INS-A1-02",
            "lab_id": "LAB-A",
            "group_id": "GRP-A1",
            "gateway_id": "GW-A1",
        },
        {
            "instrument_id": "INS-A2-01",
            "lab_id": "LAB-A",
            "group_id": "GRP-A2",
            "gateway_id": "GW-A2",
        },
        {
            "instrument_id": "INS-A2-02",
            "lab_id": "LAB-A",
            "group_id": "GRP-A2",
            "gateway_id": "GW-A2",
        },
        {
            "instrument_id": "INS-B1-01",
            "lab_id": "LAB-B",
            "group_id": "GRP-B1",
            "gateway_id": "GW-B1",
        },
        {
            "instrument_id": "INS-B1-02",
            "lab_id": "LAB-B",
            "group_id": "GRP-B1",
            "gateway_id": "GW-B1",
        },
    ]


def build_topology(variant: str = "clean") -> dict[str, Any]:
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}")
    labs = [{"lab_id": "LAB-A"}, {"lab_id": "LAB-B"}]
    gateways = [
        {"gateway_id": "GW-A1", "lab_id": "LAB-A"},
        {"gateway_id": "GW-A2", "lab_id": "LAB-A"},
        {"gateway_id": "GW-B1", "lab_id": "LAB-B"},
    ]
    groups = [
        {"group_id": "GRP-A1", "lab_id": "LAB-A", "gateway_id": "GW-A1"},
        {"group_id": "GRP-A2", "lab_id": "LAB-A", "gateway_id": "GW-A2"},
        {"group_id": "GRP-B1", "lab_id": "LAB-B", "gateway_id": "GW-B1"},
    ]
    instruments = _instruments()

    def edge(left: str, right: str, kind: str) -> dict[str, str]:
        return {
            "edge_id": "E-" + "-".join(sorted((left, right))),
            "source": left,
            "target": right,
            "kind": kind,
        }

    edges: list[dict[str, str]] = [
        edge("LAB-A", "GW-A1", "lab-gateway"),
        edge("LAB-A", "GW-A2", "lab-gateway"),
        edge("LAB-B", "GW-B1", "lab-gateway"),
        edge("GW-A1", "GRP-A1", "gateway-group"),
        edge("GW-A2", "GRP-A2", "gateway-group"),
        edge("GW-B1", "GRP-B1", "gateway-group"),
    ]
    for instrument in instruments:
        edges.append(edge(instrument["instrument_id"], instrument["group_id"], "instrument-group"))
        edges.append(edge(instrument["instrument_id"], instrument["gateway_id"], "instrument-gateway"))

    removed_edge: str | None = None
    if variant == "topology_break":
        removed_edge = "E-GRP-A2-GW-A2"
        edges = [item for item in edges if item["edge_id"] != removed_edge]

    return {
        "version": 1,
        "variant": variant,
        "labs": labs,
        "gateways": gateways,
        "groups": groups,
        "instruments": instruments,
        "edges": edges,
        "window_width": 60.0,
        "similarity_threshold": 0.55,
        "variant_info": {
            "removed_edge": removed_edge,
            "description": {
                "clean": "baseline with duplicate, late, and split-bait events",
                "type_conflict": "adds mutually exclusive shutdown/startup events on one instrument",
                "topology_break": "removes the GRP-A2 to GW-A2 topology edge",
            }[variant],
        },
    }


_BASE_EVENTS: list[dict[str, Any]] = [
    # Window 0: gateway GW-A1 fault propagation, GW-A2 peer readings, LAB-B thermal event.
    {
        "event_id": "EV-0001",
        "node_id": "INS-A1-01",
        "event_type": "reading_limit",
        "event_time": 8.0,
        "value": 88.2,
        "duration": 3.0,
    },
    {
        "event_id": "EV-0002",
        "node_id": "INS-A1-02",
        "event_type": "reading_limit",
        "event_time": 14.5,
        "value": 87.4,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0003",
        "node_id": "GW-A1",
        "event_type": "transport_interrupt",
        "event_time": 21.0,
        "value": 70.0,
        "duration": 12.0,
    },
    {
        "event_id": "EV-0004",
        "node_id": "INS-A1-01",
        "event_type": "reading_limit",
        "event_time": 8.6,
        "value": 88.1,
        "duration": 3.0,
        "duplicate_of": "EV-0001",
    },
    {
        "event_id": "EV-0005",
        "node_id": "GW-A1",
        "event_type": "shutdown",
        "event_time": 25.0,
        "value": 3.0,
        "duration": 15.0,
        "split_bait": "different type and value from the reading cluster",
    },
    {
        "event_id": "EV-0006",
        "node_id": "INS-A1-02",
        "event_type": "retransmit",
        "event_time": 29.0,
        "value": 72.0,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0007",
        "node_id": "INS-A1-01",
        "event_type": "calibration_due",
        "event_time": 36.0,
        "value": 64.0,
        "duration": 0.0,
    },
    {
        "event_id": "EV-0008",
        "node_id": "INS-A1-02",
        "event_type": "recovery_confirm",
        "event_time": 55.0,
        "value": 75.0,
        "duration": 1.0,
    },
    {
        "event_id": "EV-0009",
        "node_id": "INS-A2-01",
        "event_type": "reading_limit",
        "event_time": 9.8,
        "value": 86.4,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0010",
        "node_id": "INS-A2-02",
        "event_type": "reading_limit",
        "event_time": 52.0,
        "value": 86.2,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0011",
        "node_id": "INS-B1-01",
        "event_type": "thermal_anomaly",
        "event_time": 9.0,
        "value": 82.0,
        "duration": 4.0,
    },
    {
        "event_id": "EV-0012",
        "node_id": "INS-B1-02",
        "event_type": "thermal_anomaly",
        "event_time": 17.0,
        "value": 80.4,
        "duration": 3.0,
    },
    {
        "event_id": "EV-0013",
        "node_id": "GW-B1",
        "event_type": "retransmit",
        "event_time": 31.0,
        "value": 78.0,
        "duration": 2.0,
    },
    # Window 1: GW-A2 thermal/calibration flow and an independent LAB-B reading cluster.
    {
        "event_id": "EV-0014",
        "node_id": "INS-A2-01",
        "event_type": "thermal_anomaly",
        "event_time": 66.0,
        "value": 79.0,
        "duration": 4.0,
    },
    {
        "event_id": "EV-0015",
        "node_id": "INS-A2-02",
        "event_type": "thermal_anomaly",
        "event_time": 72.0,
        "value": 81.0,
        "duration": 3.0,
    },
    {
        "event_id": "EV-0016",
        "node_id": "GW-A2",
        "event_type": "retransmit",
        "event_time": 80.0,
        "value": 76.0,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0017",
        "node_id": "INS-A2-02",
        "event_type": "calibration_action",
        "event_time": 88.0,
        "value": 69.0,
        "duration": 6.0,
    },
    {
        "event_id": "EV-0018",
        "node_id": "INS-A2-01",
        "event_type": "recovery_confirm",
        "event_time": 99.0,
        "value": 73.0,
        "duration": 1.0,
    },
    {
        "event_id": "EV-0019",
        "node_id": "INS-B1-01",
        "event_type": "reading_limit",
        "event_time": 61.0,
        "value": 12.0,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0020",
        "node_id": "INS-B1-02",
        "event_type": "reading_limit",
        "event_time": 69.0,
        "value": 11.4,
        "duration": 2.0,
    },
    # Window 2: cross-gateway LAB-A propagation and separate LAB-B thermal cluster.
    {
        "event_id": "EV-0021",
        "node_id": "INS-A1-01",
        "event_type": "reading_limit",
        "event_time": 124.0,
        "value": 86.0,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0022",
        "node_id": "INS-A2-02",
        "event_type": "reading_limit",
        "event_time": 130.0,
        "value": 85.0,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0023",
        "node_id": "GW-A2",
        "event_type": "transport_interrupt",
        "event_time": 138.0,
        "value": 74.0,
        "duration": 8.0,
    },
    {
        "event_id": "EV-0024",
        "node_id": "INS-A1-02",
        "event_type": "recovery_confirm",
        "event_time": 147.0,
        "value": 73.0,
        "duration": 1.0,
    },
    {
        "event_id": "EV-0025",
        "node_id": "INS-B1-01",
        "event_type": "thermal_anomaly",
        "event_time": 121.0,
        "value": 83.0,
        "duration": 3.0,
    },
    {
        "event_id": "EV-0026",
        "node_id": "INS-B1-02",
        "event_type": "thermal_anomaly",
        "event_time": 127.0,
        "value": 84.0,
        "duration": 3.0,
    },
    # Window 3: maintenance and recovery nodes, plus LAB-B transport interruption.
    {
        "event_id": "EV-0027",
        "node_id": "INS-A1-01",
        "event_type": "calibration_due",
        "event_time": 186.0,
        "value": 63.0,
        "duration": 0.0,
    },
    {
        "event_id": "EV-0028",
        "node_id": "INS-A1-01",
        "event_type": "calibration_action",
        "event_time": 192.0,
        "value": 66.0,
        "duration": 7.0,
    },
    {
        "event_id": "EV-0029",
        "node_id": "INS-A1-02",
        "event_type": "recovery_confirm",
        "event_time": 205.0,
        "value": 72.0,
        "duration": 1.0,
    },
    {
        "event_id": "EV-0030",
        "node_id": "GW-A1",
        "event_type": "transport_interrupt",
        "event_time": 214.0,
        "value": 71.0,
        "duration": 6.0,
    },
    {
        "event_id": "EV-0031",
        "node_id": "INS-B1-01",
        "event_type": "transport_interrupt",
        "event_time": 184.0,
        "value": 70.0,
        "duration": 7.0,
    },
    {
        "event_id": "EV-0032",
        "node_id": "INS-B1-02",
        "event_type": "transport_interrupt",
        "event_time": 190.0,
        "value": 69.0,
        "duration": 5.0,
    },
    {
        "event_id": "EV-0033",
        "node_id": "GW-B1",
        "event_type": "recovery_confirm",
        "event_time": 210.0,
        "value": 75.0,
        "duration": 1.0,
    },
    # Window 4: a cross-gateway startup/recovery cluster and a lone LAB-B reading.
    {
        "event_id": "EV-0034",
        "node_id": "INS-A1-01",
        "event_type": "thermal_anomaly",
        "event_time": 246.0,
        "value": 82.0,
        "duration": 3.0,
    },
    {
        "event_id": "EV-0035",
        "node_id": "INS-A2-01",
        "event_type": "startup",
        "event_time": 255.0,
        "value": 80.0,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0036",
        "node_id": "INS-A2-02",
        "event_type": "startup",
        "event_time": 260.0,
        "value": 81.0,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0037",
        "node_id": "GW-A2",
        "event_type": "recovery_confirm",
        "event_time": 272.0,
        "value": 78.0,
        "duration": 1.0,
    },
    {
        "event_id": "EV-0038",
        "node_id": "INS-B1-02",
        "event_type": "thermal_anomaly",
        "event_time": 248.0,
        "value": 82.0,
        "duration": 2.0,
    },
    {
        "event_id": "EV-0039",
        "node_id": "INS-B1-01",
        "event_type": "reading_limit",
        "event_time": 280.0,
        "value": 13.0,
        "duration": 2.0,
    },
]


_LATE_EVENTS: list[dict[str, Any]] = [
    {
        "event_id": "EV-LATE-01",
        "node_id": "INS-A1-02",
        "event_type": "reading_limit",
        "event_time": 51.0,
        "value": 88.4,
        "duration": 2.0,
        "late": True,
    },
    {
        "event_id": "EV-LATE-02",
        "node_id": "INS-A2-01",
        "event_type": "thermal_anomaly",
        "event_time": 70.0,
        "value": 80.2,
        "duration": 3.0,
        "late": True,
    },
    {
        "event_id": "EV-LATE-03",
        "node_id": "INS-B1-01",
        "event_type": "reading_limit",
        "event_time": 63.0,
        "value": 12.1,
        "duration": 2.0,
        "late": True,
    },
    {
        "event_id": "EV-LATE-04",
        "node_id": "GW-A1",
        "event_type": "retransmit",
        "event_time": 27.0,
        "value": 71.0,
        "duration": 2.0,
        "late": True,
    },
]


_CONFLICT_EVENTS: list[dict[str, Any]] = [
    {
        "event_id": "EV-CONFLICT-01",
        "node_id": "INS-A1-01",
        "event_type": "shutdown",
        "event_time": 30.0,
        "value": 20.0,
        "duration": 8.0,
        "type_conflict": True,
    },
    {
        "event_id": "EV-CONFLICT-02",
        "node_id": "INS-A1-01",
        "event_type": "startup",
        "event_time": 30.4,
        "value": 95.0,
        "duration": 2.0,
        "type_conflict": True,
    },
]


def build_events(seed: int, variant: str = "clean") -> list[dict[str, Any]]:
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}")
    topology = topology_from_dict(build_topology(variant))

    templates = list(_BASE_EVENTS)
    if variant == "type_conflict":
        templates.extend(_CONFLICT_EVENTS)
    templates.extend(_LATE_EVENTS)

    events: list[dict[str, Any]] = []
    base_arrival = 0
    late_arrival = 90
    for index, template in enumerate(templates):
        node = topology.nodes[template["node_id"]]
        late = bool(template.get("late"))
        if late:
            late_arrival += 1
            arrival_seq = late_arrival
        else:
            base_arrival += 1
            arrival_seq = base_arrival
        event = {
            "event_id": template["event_id"],
            "node_id": template["node_id"],
            "node_kind": node.kind,
            "lab_id": node.lab_id,
            "group_id": node.group_id or template["node_id"],
            "event_type": template["event_type"],
            "event_time": round(
                template["event_time"] + _jitter(seed, f"{template['event_id']}:time", 0.25), 3
            ),
            "arrival_seq": arrival_seq,
            "value": round(
                template["value"] + _jitter(seed, f"{template['event_id']}:value", 0.12), 3
            ),
            "duration": round(
                max(0.0, template["duration"] + _jitter(seed, f"{template['event_id']}:duration", 0.2)), 3
            ),
        }
        for optional in ("duplicate_of", "split_bait", "late", "type_conflict"):
            if optional in template:
                event[optional] = template[optional]
        events.append(event)

    events.sort(key=lambda item: (item["arrival_seq"], item["event_id"]))
    return events


def generate_sample(seed: int, variant: str, out_dir: str | Path) -> dict[str, Any]:
    if variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}")
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    topology = build_topology(variant)
    events = build_events(seed, variant)

    topology_path = out_path / "topology.json"
    events_path = out_path / "events.json"
    topology_path.write_text(
        json.dumps(topology, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    events_path.write_text(
        json.dumps(events, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    manifest = {
        "seed": seed,
        "variant": variant,
        "topology": topology_path.name,
        "events": events_path.name,
        "event_count": len(events),
        "window_width": topology["window_width"],
        "similarity_threshold": topology["similarity_threshold"],
        "duplicate_event_ids": [item["event_id"] for item in events if "duplicate_of" in item],
        "late_event_ids": [item["event_id"] for item in events if item.get("late")],
        "split_bait_event_ids": [item["event_id"] for item in events if "split_bait" in item],
        "removed_edge": topology.get("variant_info", {}).get("removed_edge"),
    }
    (out_path / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return manifest


def load_events(path: str | Path) -> list[Event]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return [Event.from_dict(item) for item in raw]
