from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from .generator import project_checksum
from .models import (
    Event,
    GroundTruthSample,
    Link,
    LinkAnomalyTruth,
    PreparedMeasurement,
    ProjectDataset,
    RawMeasurement,
    StructuralError,
    Terminal,
    Topology,
)


INTEGER_FIELDS = (
    "t1_terminal_tx_us",
    "t2_platform_rx_us",
    "t3_platform_tx_us",
    "t4_terminal_rx_us",
)


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_terminals(document: dict[str, Any]) -> list[Terminal]:
    terminals: list[Terminal] = []
    for item in document["terminals"]:
        terminal_id = str(item["terminal_id"])
        serving = tuple(str(value) for value in item["serving_access_point_ids"])
        home = str(item["home_access_point_id"])
        if home not in serving:
            serving = (home, *serving)
        terminals.append(
            Terminal(
                terminal_id=terminal_id,
                vehicle_type=str(item["vehicle_type"]),
                plate=str(item["plate"]),
                home_access_point_id=home,
                serving_access_point_ids=tuple(dict.fromkeys(serving)),
            )
        )
    return terminals


def _parse_topology(document: dict[str, Any]) -> Topology:
    links: dict[str, Link] = {}
    for item in document["links"]:
        link = Link(
            link_id=str(item["link_id"]),
            node_a=str(item["node_a"]),
            node_b=str(item["node_b"]),
            kind=str(item["kind"]),
            base_delay_us=float(item["base_delay_us"]),
            capacity_mbps=float(item.get("capacity_mbps", 0.0)),
        )
        if link.link_id in links:
            raise ValueError(f"duplicate topology link {link.link_id}")
        links[link.link_id] = link
    nodes = tuple(str(node) for node in document["nodes"])
    platform_node = str(document["platform_node_id"])
    if platform_node not in nodes:
        raise ValueError(f"platform node {platform_node} is not in topology nodes")
    return Topology(nodes=nodes, links=links, platform_node=platform_node)


def _parse_events(document: dict[str, Any]) -> list[Event]:
    events = [
        Event(
            event_id=str(item["event_id"]),
            event_type=str(item["event_type"]),
            terminal_id=str(item["terminal_id"]),
            time_us=int(item["time_us"]),
            from_access_point_id=str(item.get("from_access_point_id", "")),
            to_access_point_id=str(item.get("to_access_point_id", "")),
            affected_link_ids=tuple(str(value) for value in item.get("affected_link_ids", [])),
            reason=str(item.get("reason", "")),
            source=str(item.get("source", "project")),
        )
        for item in document["events"]
    ]
    events.sort(key=lambda item: (item.time_us, item.event_id))
    return events


def _parse_ground_truth(
    path: Path,
) -> tuple[list[GroundTruthSample], list[LinkAnomalyTruth]]:
    if not path.exists():
        return [], []
    document = _load_json(path)
    samples = [
        GroundTruthSample(
            message_id=str(item["message_id"]),
            terminal_id=str(item["terminal_id"]),
            platform_time_us=int(item["platform_time_us"]),
            true_bias_us=float(item["true_bias_us"]),
            true_one_way_us=float(item["true_one_way_us"]),
            path_baseline_us=float(item["path_baseline_us"]),
            route_link_ids=tuple(str(value) for value in item["route_link_ids"]),
            injected_outlier=bool(item["injected_outlier"]),
            outlier_kind=str(item.get("outlier_kind", "")),
            clock_event_id=str(item.get("clock_event_id", "")),
            transient_kind=str(item.get("transient_kind", "")),
        )
        for item in document.get("samples", [])
    ]
    anomalies = [
        LinkAnomalyTruth(
            link_id=str(item["link_id"]),
            start_us=int(item["start_us"]),
            end_us=int(item["end_us"]),
            extra_delay_us=float(item["extra_delay_us"]),
            cause=str(item["cause"]),
        )
        for item in document.get("link_anomalies", [])
    ]
    return samples, anomalies


def load_project(project_dir: str | Path) -> ProjectDataset:
    root = Path(project_dir).resolve()
    manifest = _load_json(root / "manifest.json")
    files = manifest.get("files", {})
    terminals = _parse_terminals(_load_json(root / files.get("terminals", "terminals.json")))
    topology = _parse_topology(_load_json(root / files.get("topology", "topology.json")))
    events = _parse_events(_load_json(root / files.get("events", "events.json")))
    ground_truth, truth_anomalies = _parse_ground_truth(
        root / files.get("ground_truth", "ground_truth.json")
    )
    terminal_map = {terminal.terminal_id: terminal for terminal in terminals}

    raw_records: list[RawMeasurement] = []
    errors: list[StructuralError] = []
    line_objects: dict[int, dict[str, Any]] = {}
    measurement_path = root / files.get("measurements", "measurements.jsonl")
    with measurement_path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                document = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(
                    StructuralError(
                        message_id="",
                        terminal_id="",
                        input_line=line_no,
                        error_code="invalid_json",
                        detail=f"{exc.msg} at column {exc.colno}",
                        raw={"line": line.rstrip("\n")},
                    )
                )
                continue
            if not isinstance(document, dict):
                errors.append(
                    StructuralError(
                        message_id="",
                        terminal_id="",
                        input_line=line_no,
                        error_code="record_not_object",
                        detail="measurement JSON value must be an object",
                        raw={"line": line.rstrip("\n")},
                    )
                )
                continue
            line_objects[line_no] = document
            message_id = str(document.get("message_id", ""))
            terminal_id = str(document.get("terminal_id", ""))
            missing = [
                field
                for field in (
                    "message_id",
                    "terminal_id",
                    "access_point_id",
                    *INTEGER_FIELDS,
                )
                if field not in document
            ]
            bad_integers = [
                field
                for field in INTEGER_FIELDS
                if field in document
                and (
                    isinstance(document[field], bool)
                    or not isinstance(document[field], int)
                )
            ]
            if missing:
                errors.append(
                    StructuralError(
                        message_id=message_id,
                        terminal_id=terminal_id,
                        input_line=line_no,
                        error_code="missing_field",
                        detail="missing fields: " + ", ".join(missing),
                        raw=document,
                    )
                )
            if bad_integers:
                errors.append(
                    StructuralError(
                        message_id=message_id,
                        terminal_id=terminal_id,
                        input_line=line_no,
                        error_code="non_integer_timestamp",
                        detail="non-integer fields: " + ", ".join(bad_integers),
                        raw=document,
                    )
                )
            if missing or bad_integers:
                continue
            raw_records.append(
                RawMeasurement(
                    message_id=message_id,
                    terminal_id=terminal_id,
                    access_point_id=str(document["access_point_id"]),
                    t1_terminal_tx_us=document["t1_terminal_tx_us"],
                    t2_platform_rx_us=document["t2_platform_rx_us"],
                    t3_platform_tx_us=document["t3_platform_tx_us"],
                    t4_terminal_rx_us=document["t4_terminal_rx_us"],
                    input_line=line_no,
                    raw=document,
                )
            )

    duplicate_groups: dict[tuple[str, int], list[RawMeasurement]] = defaultdict(list)
    for record in raw_records:
        duplicate_groups[(record.terminal_id, record.t4_terminal_rx_us)].append(record)

    rejected_lines: set[int] = set()
    for group in duplicate_groups.values():
        if len(group) < 2:
            continue
        lines = ", ".join(str(item.input_line) for item in group)
        message_ids = ", ".join(item.message_id for item in group)
        for record in group:
            rejected_lines.add(record.input_line)
            errors.append(
                StructuralError(
                    message_id=record.message_id,
                    terminal_id=record.terminal_id,
                    input_line=record.input_line,
                    error_code="duplicate_terminal_rx",
                    detail=(
                        f"terminal receive clock {record.t4_terminal_rx_us} appears "
                        f"{len(group)} times (lines {lines}; messages {message_ids})"
                    ),
                    raw=record.raw,
                )
            )

    previous_clock: dict[str, RawMeasurement] = {}
    for record in shortlist_by_file_order(raw_records):
        previous = previous_clock.get(record.terminal_id)
        if previous and record.t1_terminal_tx_us < previous.t1_terminal_tx_us:
            rejected_lines.add(record.input_line)
            errors.append(
                StructuralError(
                    message_id=record.message_id,
                    terminal_id=record.terminal_id,
                    input_line=record.input_line,
                    error_code="terminal_clock_regression",
                    detail=(
                        f"t1 {record.t1_terminal_tx_us} is earlier than previous record "
                        f"{previous.message_id} t1 {previous.t1_terminal_tx_us} "
                        f"at line {previous.input_line}"
                    ),
                    raw=record.raw,
                )
            )
        previous_clock[record.terminal_id] = record

    prepared: list[PreparedMeasurement] = []
    for record in raw_records:
        if record.input_line in rejected_lines:
            continue
        terminal = terminal_map.get(record.terminal_id)
        if terminal is None:
            errors.append(
                StructuralError(
                    message_id=record.message_id,
                    terminal_id=record.terminal_id,
                    input_line=record.input_line,
                    error_code="unknown_terminal",
                    detail=f"terminal {record.terminal_id} is not registered",
                    raw=record.raw,
                )
            )
            continue
        if record.access_point_id not in terminal.serving_access_point_ids:
            errors.append(
                StructuralError(
                    message_id=record.message_id,
                    terminal_id=record.terminal_id,
                    input_line=record.input_line,
                    error_code="unknown_access_point",
                    detail=(
                        f"access point {record.access_point_id} is not registered for "
                        f"{record.terminal_id}"
                    ),
                    raw=record.raw,
                )
            )
            continue
        try:
            route = topology.route_for(record.terminal_id, record.access_point_id)
        except KeyError as exc:
            errors.append(
                StructuralError(
                    message_id=record.message_id,
                    terminal_id=record.terminal_id,
                    input_line=record.input_line,
                    error_code="unroutable_access_point",
                    detail=str(exc),
                    raw=record.raw,
                )
            )
            continue
        rtt = float(
            (record.t4_terminal_rx_us - record.t1_terminal_tx_us)
            - (record.t3_platform_tx_us - record.t2_platform_rx_us)
        )
        bias_observation = float(
            ((record.t4_terminal_rx_us - record.t3_platform_tx_us)
             - (record.t2_platform_rx_us - record.t1_terminal_tx_us))
            / 2.0
        )
        platform_time = int((record.t2_platform_rx_us + record.t3_platform_tx_us) // 2)
        prepared.append(
            PreparedMeasurement(
                raw=record,
                platform_time_us=platform_time,
                rtt_us=rtt,
                bias_observation_us=bias_observation,
                one_way_observation_us=rtt / 2.0,
                rtt_cap_us=4.0 * route.baseline_us,
                route=route,
            )
        )

    prepared_by_terminal: dict[str, list[PreparedMeasurement]] = {
        terminal.terminal_id: [] for terminal in terminals
    }
    for item in sorted(
        prepared,
        key=lambda value: (
            value.raw.terminal_id,
            value.raw.t1_terminal_tx_us,
            value.raw.t4_terminal_rx_us,
            value.raw.message_id,
            value.raw.input_line,
        ),
    ):
        prepared_by_terminal[item.raw.terminal_id].append(item)
    for terminal_id, values in prepared_by_terminal.items():
        prepared_by_terminal[terminal_id] = [
            PreparedMeasurement(
                raw=item.raw,
                platform_time_us=item.platform_time_us,
                rtt_us=item.rtt_us,
                bias_observation_us=item.bias_observation_us,
                one_way_observation_us=item.one_way_observation_us,
                rtt_cap_us=item.rtt_cap_us,
                route=item.route,
                sequence_no=index,
            )
            for index, item in enumerate(values, start=1)
        ]

    errors.sort(key=lambda item: (item.input_line, item.error_code, item.message_id))
    return ProjectDataset(
        project_dir=str(root),
        manifest=manifest,
        terminals=terminals,
        topology=topology,
        events=events,
        prepared_by_terminal=prepared_by_terminal,
        structural_errors=errors,
        ground_truth=ground_truth,
        ground_truth_anomalies=truth_anomalies,
        fingerprint=project_checksum(root),
    )


def shortlist_by_file_order(records: list[RawMeasurement]) -> list[RawMeasurement]:
    return sorted(records, key=lambda item: item.input_line)


def raw_record_from_document(
    document: dict[str, Any],
    input_line: int,
) -> RawMeasurement:
    return RawMeasurement(
        message_id=str(document["message_id"]),
        terminal_id=str(document["terminal_id"]),
        access_point_id=str(document["access_point_id"]),
        t1_terminal_tx_us=int(document["t1_terminal_tx_us"]),
        t2_platform_rx_us=int(document["t2_platform_rx_us"]),
        t3_platform_tx_us=int(document["t3_platform_tx_us"]),
        t4_terminal_rx_us=int(document["t4_terminal_rx_us"]),
        input_line=input_line,
        raw=document,
    )
