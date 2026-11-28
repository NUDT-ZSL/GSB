from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any


FORMAT_VERSION = "1.0"
TIME_UNIT_US = 1
START_US = 1_800_000_000_000_000
SAMPLE_PERIOD_US = 1_000_000
SAMPLE_COUNT = 146
DEFAULT_SEED = 20261129


@dataclass(frozen=True)
class TerminalSpec:
    terminal_id: str
    vehicle_type: str
    plate: str
    home_ap: str
    backup_ap: str
    base_bias_us: int
    wireless_base_us: int
    backup_wireless_base_us: int


@dataclass(frozen=True)
class EventSpec:
    event_id: str
    terminal_id: str
    offset_us: int
    to_ap: str
    clock_jump_us: int
    reason: str


@dataclass(frozen=True)
class AnomalySpec:
    link_id: str
    start_us: int
    end_us: int
    extra_us: int
    cause: str


TERMINALS = (
    TerminalSpec("T01", "baggage_tug", "沪A-G01", "AP1", "AP2", 128_400, 2_350, 2_700),
    TerminalSpec("T02", "baggage_tug", "沪A-G02", "AP2", "AP3", -74_200, 2_550, 2_900),
    TerminalSpec("T03", "fuel_truck", "沪A-F03", "AP3", "AP4", 43_900, 2_750, 3_050),
    TerminalSpec("T04", "baggage_tug", "沪A-G04", "AP1", "AP2", -210_600, 2_450, 2_800),
    TerminalSpec("T05", "fuel_truck", "沪A-F05", "AP1", "AP2", 91_300, 2_400, 2_650),
    TerminalSpec("T06", "shuttle_bus", "沪A-S06", "AP4", "AP3", -18_700, 2_850, 2_600),
    TerminalSpec("T07", "shuttle_bus", "沪A-S07", "AP4", "AP3", 167_200, 2_900, 2_650),
    TerminalSpec("T08", "baggage_tug", "沪A-G08", "AP2", "AP1", -139_500, 2_500, 2_750),
)


EVENT_SPECS = (
    EventSpec("EVT-0001", "T01", 28_000_000, "AP2", 7_200, "cross_ap_handover"),
    EventSpec("EVT-0002", "T02", 52_000_000, "AP3", 0, "vehicle_moves_to_stand"),
    EventSpec("EVT-0003", "T03", 78_000_000, "AP4", -5_400, "wireless_reselection"),
    EventSpec("EVT-0004", "T06", 90_000_000, "AP3", 0, "vehicle_moves_to_gate"),
    EventSpec("EVT-0005", "T05", 102_000_000, "AP2", 3_500, "cross_ap_handover"),
    EventSpec("EVT-0006", "T07", 122_000_000, "AP3", 9_400, "wireless_reselection"),
    EventSpec("EVT-0007", "T08", 142_000_000, "AP1", 0, "vehicle_moves_to_stand"),
)


ANOMALY_SPECS = (
    AnomalySpec("L-CORE1-PLATFORM", 40_000_000, 66_000_000, 1_800, "backbone_congestion"),
    AnomalySpec("WL-T02-AP3", 64_000_000, 77_000_000, 2_100, "wireless_degradation"),
    AnomalySpec("L-CORE2-PLATFORM", 88_000_000, 113_000_000, 2_350, "backbone_congestion"),
    AnomalySpec("L-AP4-SW2", 90_000_000, 108_000_000, 950, "backbone_degradation"),
)


BACKBONE_LINKS = (
    ("L-AP1-SW1", "AP1", "SW1", 360, 1_000),
    ("L-AP2-SW1", "AP2", "SW1", 430, 1_000),
    ("L-AP2-CORE1", "AP2", "CORE1", 750, 1_500),
    ("L-AP3-SW2", "AP3", "SW2", 390, 1_000),
    ("L-AP4-SW2", "AP4", "SW2", 470, 1_000),
    ("L-SW1-CORE1", "SW1", "CORE1", 520, 2_000),
    ("L-SW2-CORE2", "SW2", "CORE2", 560, 2_000),
    ("L-CORE1-CORE2", "CORE1", "CORE2", 450, 4_000),
    ("L-CORE1-PLATFORM", "CORE1", "PLATFORM", 310, 4_000),
    ("L-CORE2-PLATFORM", "CORE2", "PLATFORM", 340, 4_000),
)


def _json_dump(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _build_topology() -> dict[str, Any]:
    nodes = {"PLATFORM", "CORE1", "CORE2", "SW1", "SW2", "AP1", "AP2", "AP3", "AP4"}
    links: list[dict[str, Any]] = []
    for spec in TERMINALS:
        nodes.add(spec.terminal_id)
        links.append(
            {
                "link_id": f"WL-{spec.terminal_id}-{spec.home_ap}",
                "node_a": spec.terminal_id,
                "node_b": spec.home_ap,
                "kind": "wireless",
                "base_delay_us": spec.wireless_base_us,
                "capacity_mbps": 54.0,
            }
        )
        links.append(
            {
                "link_id": f"WL-{spec.terminal_id}-{spec.backup_ap}",
                "node_a": spec.terminal_id,
                "node_b": spec.backup_ap,
                "kind": "wireless",
                "base_delay_us": spec.backup_wireless_base_us,
                "capacity_mbps": 48.0,
            }
        )
    for link_id, node_a, node_b, delay, capacity in BACKBONE_LINKS:
        links.append(
            {
                "link_id": link_id,
                "node_a": node_a,
                "node_b": node_b,
                "kind": "backbone",
                "base_delay_us": delay,
                "capacity_mbps": float(capacity),
            }
        )
    return {
        "schema_version": FORMAT_VERSION,
        "time_unit": "microsecond",
        "platform_node_id": "PLATFORM",
        "nodes": sorted(nodes),
        "links": links,
    }


def _build_terminals() -> dict[str, Any]:
    return {
        "schema_version": FORMAT_VERSION,
        "terminals": [
            {
                "terminal_id": spec.terminal_id,
                "vehicle_type": spec.vehicle_type,
                "plate": spec.plate,
                "home_access_point_id": spec.home_ap,
                "serving_access_point_ids": [spec.home_ap, spec.backup_ap],
            }
            for spec in TERMINALS
        ],
    }


def _build_events() -> dict[str, Any]:
    events = []
    current_ap = {spec.terminal_id: spec.home_ap for spec in TERMINALS}
    for spec in sorted(EVENT_SPECS, key=lambda item: (item.offset_us, item.event_id)):
        terminal = next(item for item in TERMINALS if item.terminal_id == spec.terminal_id)
        from_ap = current_ap[spec.terminal_id]
        events.append(
            {
                "event_id": spec.event_id,
                "event_type": "handover" if spec.clock_jump_us else "move",
                "terminal_id": spec.terminal_id,
                "time_us": START_US + spec.offset_us,
                "from_access_point_id": from_ap,
                "to_access_point_id": spec.to_ap,
                "affected_link_ids": [
                    f"WL-{terminal.terminal_id}-{from_ap}",
                    f"WL-{terminal.terminal_id}-{spec.to_ap}",
                ],
                "reason": spec.reason,
            }
        )
        current_ap[spec.terminal_id] = spec.to_ap
    return {
        "schema_version": FORMAT_VERSION,
        "time_clock": "platform",
        "ordering": "time_us_then_event_id",
        "events": events,
    }


def _link_map(topology: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["link_id"]: item for item in topology["links"]}


def _adjacency(topology: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {node: [] for node in topology["nodes"]}
    for link in topology["links"]:
        result[link["node_a"]].append(link)
        result[link["node_b"]].append(link)
    return result


def _route(
    topology: dict[str, Any],
    adjacency: dict[str, list[dict[str, Any]]],
    terminal_id: str,
    access_point_id: str,
) -> tuple[list[str], float]:
    wireless = next(
        link
        for link in adjacency[terminal_id]
        if link["kind"] == "wireless" and access_point_id in (link["node_a"], link["node_b"])
    )
    distances = {node: math.inf for node in topology["nodes"]}
    previous: dict[str, tuple[str, str]] = {}
    distances[access_point_id] = 0.0
    unvisited = set(topology["nodes"])
    while unvisited:
        current = min(unvisited, key=lambda node: distances[node])
        if distances[current] == math.inf:
            break
        if current == topology["platform_node_id"]:
            break
        unvisited.remove(current)
        for link in adjacency[current]:
            neighbor = link["node_b"] if link["node_a"] == current else link["node_a"]
            if neighbor not in unvisited:
                continue
            candidate = distances[current] + link["base_delay_us"]
            if candidate < distances[neighbor]:
                distances[neighbor] = candidate
                previous[neighbor] = (current, link["link_id"])
    links = [wireless["link_id"]]
    cursor = topology["platform_node_id"]
    backhaul: list[str] = []
    while cursor != access_point_id:
        cursor, link_id = previous[cursor]
        backhaul.append(link_id)
    links.extend(reversed(backhaul))
    baseline = sum(_link_map(topology)[link_id]["base_delay_us"] for link_id in links)
    return links, float(baseline)


def _active_clock(
    terminal_id: str,
    time_us: int,
    current_bias: int,
    event_index: dict[str, list[EventSpec]],
) -> tuple[int, str, list[str]]:
    applied: list[str] = []
    for spec in event_index.get(terminal_id, []):
        if START_US + spec.offset_us <= time_us:
            current_bias += spec.clock_jump_us
            if spec.clock_jump_us:
                applied.append(spec.event_id)
    return current_bias, (applied[-1] if applied else ""), applied


def generate_project(output_dir: str | Path, seed: int = DEFAULT_SEED, force: bool = False) -> Path:
    output = Path(output_dir)
    if output.exists() and any(output.iterdir()) and not force:
        raise FileExistsError(f"{output} is not empty; use force=True")
    output.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)

    terminals_doc = _build_terminals()
    topology = _build_topology()
    events_doc = _build_events()
    link_map = _link_map(topology)
    adjacency = _adjacency(topology)
    event_index: dict[str, list[EventSpec]] = {}
    for spec in EVENT_SPECS:
        event_index.setdefault(spec.terminal_id, []).append(spec)
    for values in event_index.values():
        values.sort(key=lambda item: item.offset_us)

    transient_specs = {
        "T01": (28_000_000, 31_500_000, 1_350, "clock_switch_transient"),
    }
    raw_records: list[dict[str, Any]] = []
    truth_samples: list[dict[str, Any]] = []
    raw_by_message: dict[str, dict[str, Any]] = {}
    clock_jump_events: list[dict[str, Any]] = []
    for spec in TERMINALS:
        current_ap = spec.home_ap
        current_bias = spec.base_bias_us
        applied_events: set[str] = set()
        last_clock_event_id = ""
        timeline_shift_us = 0
        terminal_events = event_index.get(spec.terminal_id, [])
        for sample_index in range(SAMPLE_COUNT):
            if spec.terminal_id == "T03" and sample_index == 22:
                timeline_shift_us = 5_500_000
            local_offset = (
                sample_index * SAMPLE_PERIOD_US
                + rng.randint(-35_000, 35_000)
                + timeline_shift_us
            )
            send_platform_us = START_US + local_offset
            for event in terminal_events:
                event_time = START_US + event.offset_us
                if event_time <= send_platform_us:
                    current_ap = event.to_ap
                    if event.event_id not in applied_events:
                        applied_events.add(event.event_id)
                        current_bias += event.clock_jump_us
                        if event.clock_jump_us:
                            last_clock_event_id = event.event_id
                            clock_jump_events.append(
                                {
                                    "event_id": event.event_id,
                                    "terminal_id": spec.terminal_id,
                                    "time_us": event_time,
                                    "jump_us": event.clock_jump_us,
                                }
                            )

            route_links, baseline = _route(topology, adjacency, spec.terminal_id, current_ap)
            path_extra = 0
            active_anomalies: list[str] = []
            for anomaly in ANOMALY_SPECS:
                if anomaly.link_id in route_links and anomaly.start_us <= local_offset < anomaly.end_us:
                    path_extra += anomaly.extra_us
                    active_anomalies.append(anomaly.link_id)
            transient_kind = ""
            transient_extra = 0
            transient = transient_specs.get(spec.terminal_id)
            if transient and transient[0] <= local_offset < transient[1]:
                transient_extra = transient[2]
                transient_kind = transient[3]
            path_noise = rng.randint(-65, 65)
            one_way = baseline + path_extra + transient_extra + path_noise
            processing_us = rng.randint(850, 1_750)

            t1 = send_platform_us + current_bias
            t2 = send_platform_us + int(round(one_way))
            t3 = t2 + processing_us
            t4 = t3 + int(round(one_way)) + current_bias
            outlier_kind = ""
            reported_one_way = one_way
            if spec.terminal_id == "T04" and sample_index == 33:
                outlier_kind = "gross_rtt"
                inflated = int(round(one_way)) + 17_500
                t2 = send_platform_us + inflated
                t3 = t2 + processing_us
                t4 = t3 + inflated + current_bias
                reported_one_way = float(inflated)
            elif spec.terminal_id == "T07" and sample_index == 71:
                outlier_kind = "negative_rtt"
                t4 = t1 + 120
                reported_one_way = (t4 - t1 - (t3 - t2)) / 2.0
            elif spec.terminal_id == "T05" and sample_index == 118:
                outlier_kind = "gross_rtt"
                inflated = int(round(one_way)) + 21_000
                t2 = send_platform_us + inflated
                t3 = t2 + processing_us
                t4 = t3 + inflated + current_bias
                reported_one_way = float(inflated)

            message_id = f"MSG-{spec.terminal_id}-{sample_index + 1:04d}"
            record = {
                "message_id": message_id,
                "terminal_id": spec.terminal_id,
                "access_point_id": current_ap,
                "t1_terminal_tx_us": int(t1),
                "t2_platform_rx_us": int(t2),
                "t3_platform_tx_us": int(t3),
                "t4_terminal_rx_us": int(t4),
            }
            raw_records.append(record)
            raw_by_message[message_id] = record
            truth_samples.append(
                {
                    "message_id": message_id,
                    "terminal_id": spec.terminal_id,
                    "platform_time_us": int((t2 + t3) // 2),
                    "true_bias_us": float(current_bias),
                    "true_one_way_us": float(reported_one_way),
                    "path_baseline_us": float(baseline),
                    "route_link_ids": route_links,
                    "injected_outlier": bool(outlier_kind),
                    "outlier_kind": outlier_kind,
                    "clock_event_id": last_clock_event_id,
                    "transient_kind": transient_kind,
                    "active_link_anomaly_ids": active_anomalies,
                    "selected_ap": current_ap,
                }
            )

    positions = [index for index, item in enumerate(raw_records) if item["terminal_id"] == "T01"]
    swap_left, swap_right = positions[49], positions[50]
    raw_records[swap_left], raw_records[swap_right] = raw_records[swap_right], raw_records[swap_left]

    duplicate_source = raw_by_message["MSG-T06-0026"]
    duplicate = dict(duplicate_source)
    duplicate["message_id"] = "DUP-T06-0026"
    duplicate["_fixture_note"] = "duplicate terminal receive clock"
    duplicate_position = next(
        index for index, item in enumerate(raw_records) if item["message_id"] == "MSG-T06-0026"
    )
    raw_records.insert(duplicate_position + 1, duplicate)

    unknown_source = raw_by_message["MSG-T03-0016"]
    unknown_ap = dict(unknown_source)
    unknown_ap["message_id"] = "BAD-T03-AP"
    unknown_ap["access_point_id"] = "AP-UNKNOWN-9"
    unknown_ap["_fixture_note"] = "unregistered access point"
    for field in (
        "t1_terminal_tx_us",
        "t2_platform_rx_us",
        "t3_platform_tx_us",
        "t4_terminal_rx_us",
    ):
        unknown_ap[field] += 200_000_000
    raw_records.append(unknown_ap)

    with (output / "measurements.jsonl").open("w", encoding="utf-8") as handle:
        for record in raw_records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")

    _json_dump(output / "terminals.json", terminals_doc)
    _json_dump(output / "topology.json", topology)
    _json_dump(output / "events.json", events_doc)

    truth_anomalies = [
        {
            "link_id": item.link_id,
            "start_us": START_US + item.start_us,
            "end_us": START_US + item.end_us,
            "extra_delay_us": float(item.extra_us),
            "cause": item.cause,
        }
        for item in ANOMALY_SPECS
    ]
    ground_truth = {
        "schema_version": FORMAT_VERSION,
        "seed": seed,
        "truth_note": "ground_truth is not consumed by the estimator",
        "clock_jump_events": sorted(clock_jump_events, key=lambda item: item["time_us"]),
        "link_anomalies": truth_anomalies,
        "samples": truth_samples,
    }
    _json_dump(output / "ground_truth.json", ground_truth)

    manifest = {
        "schema_version": FORMAT_VERSION,
        "generator": "gsb.generator",
        "generator_version": "1.0.0",
        "seed": seed,
        "time_unit_us": TIME_UNIT_US,
        "start_platform_time_us": START_US,
        "platform_node_id": "PLATFORM",
        "files": {
            "terminals": "terminals.json",
            "topology": "topology.json",
            "measurements": "measurements.jsonl",
            "events": "events.json",
            "ground_truth": "ground_truth.json",
        },
        "counts": {
            "terminals": len(TERMINALS),
            "links": len(topology["links"]),
            "events": len(events_doc["events"]),
            "measurement_lines": len(raw_records),
            "ground_truth_samples": len(truth_samples),
            "injected_outliers": sum(1 for item in truth_samples if item["injected_outlier"]),
        },
        "clock_definition": "bias_us = terminal_clock_us - platform_clock_us",
        "measurement_equation": {
            "rtt_us": "(t4 - t1) - (t3 - t2)",
            "one_way_delay_us": "rtt_us / 2",
            "bias_us": "((t4 - t3) - (t2 - t1)) / 2",
        },
        "rejection_rule": "rtt_us <= 0 or rtt_us / 2 > 2 * route_baseline_us",
        "structural_fixtures": [
            "one duplicate terminal receive clock",
            "one unregistered access point",
            "two same-terminal records swapped in file order",
        ],
    }
    _json_dump(output / "manifest.json", manifest)
    checksums = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(output.iterdir())
        if path.is_file() and path.name != "checksums.json"
    }
    _json_dump(output / "checksums.json", {"sha256": checksums})
    return output


def project_checksum(project_dir: str | Path) -> str:
    root = Path(project_dir)
    digest = hashlib.sha256()
    for name in ("manifest.json", "terminals.json", "topology.json", "measurements.jsonl", "events.json"):
        digest.update(name.encode("ascii"))
        digest.update((root / name).read_bytes())
    return digest.hexdigest()
