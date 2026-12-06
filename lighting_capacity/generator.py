"""Deterministic local lighting-terminal report generator."""

from __future__ import annotations

import csv
import hashlib
import math
from datetime import timedelta
from pathlib import Path
from typing import Any

import numpy as np

from .constants import DIMENSIONS
from .ingest import aggregate_reports
from .utils import (
    format_datetime,
    parse_datetime,
    rounded,
    sha256_json,
    write_json,
)


COMMON_LOAD_ENVELOPE: list[tuple[float, float]] = [
    (0, 0.45),
    (18, 0.50),
    (34, 0.70),
    (44, 0.72),
    (50, 0.72),
    (57, 1.12),
    (64, 1.11),
    (83, 1.08),
    (101, 1.10),
]

LOAD_ENVELOPES: dict[str, list[tuple[float, float]]] = {
    dimension: COMMON_LOAD_ENVELOPE for dimension in DIMENSIONS
}

DEFAULT_TRUE_CURVES = {
    "latency_ms": {
        "base": 42.0,
        "linear_per_pressure": 4.0,
        "rise": 145.0,
        "tau_pressure": 0.28,
    },
    "error_rate": {
        "base": 0.003,
        "linear_per_pressure": 0.003,
        "rise": 0.12,
        "tau_pressure": 0.32,
    },
}


def normalized_envelope(dimension: str, minute_index: int) -> float:
    points = LOAD_ENVELOPES[dimension]
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return float(np.interp(minute_index, xs, ys))


def saturation_crossing(dimension: str) -> int | None:
    """Return the first minute whose normalized load reaches 1.0."""

    points = LOAD_ENVELOPES[dimension]
    for left, right in zip(points, points[1:]):
        x0, y0 = left
        x1, y1 = right
        if y0 <= 1.0 <= y1 and y1 != y0:
            fraction = (1.0 - y0) / (y1 - y0)
            return int(round(x0 + fraction * (x1 - x0)))
    return None


def dimension_gap_minutes(config: dict[str, Any]) -> dict[str, list[int]]:
    result: dict[str, list[int]] = {}
    for dimension, windows in config["generator"].get("dimension_gap_windows", {}).items():
        minutes: set[int] = set()
        for begin, end in windows:
            minutes.update(range(int(begin), int(end) + 1))
        result[dimension] = sorted(minutes)
    return result


def _rng_for(seed: int, terminal_id: str, minute_index: int) -> np.random.Generator:
    payload = f"{seed}:{terminal_id}:{minute_index}".encode("utf-8")
    value = int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")
    return np.random.default_rng(value)


def _true_metric(
    metric: str, pressure: float, parameters: dict[str, Any]
) -> float:
    params = parameters[metric]
    excess = max(0.0, pressure - 1.0)
    if metric == "latency_ms":
        return (
            params["base"]
            + params["linear_per_pressure"] * pressure
            + params["rise"] * (1.0 - math.exp(-excess / params["tau_pressure"]))
        )
    if metric == "error_rate":
        return min(
            1.0,
            params["base"]
            + params["linear_per_pressure"] * pressure
            + params["rise"] * (1.0 - math.exp(-excess / params["tau_pressure"]))
        )
    raise KeyError(metric)


def _distribute_events(
    active_terminals: list[str],
    target_events: int,
    maximum_per_terminal: int,
    rng: np.random.Generator,
) -> dict[str, int]:
    if target_events <= 0 or not active_terminals:
        return {}
    if target_events <= len(active_terminals):
        chosen = rng.choice(len(active_terminals), size=target_events, replace=False)
        return {active_terminals[int(index)]: 1 for index in sorted(chosen)}

    target_events = min(target_events, len(active_terminals) * maximum_per_terminal)
    counts = {terminal_id: 1 for terminal_id in active_terminals}
    remaining = target_events - len(active_terminals)
    ranking = rng.permutation(len(active_terminals))
    cursor = 0
    while remaining > 0:
        terminal_id = active_terminals[int(ranking[cursor % len(ranking)])]
        if counts[terminal_id] < maximum_per_terminal:
            counts[terminal_id] += 1
            remaining -= 1
        cursor += 1
        if cursor > len(ranking) * maximum_per_terminal:
            break
    return counts


def _make_event(
    *,
    terminal_id: str,
    minute_start: Any,
    second: int,
    connection_count: int,
    command_count: int,
    pressure: float,
    true_curves: dict[str, Any],
    seed: int,
    minute_index: int,
    ingest_sequence: int,
    source: str = "synthetic",
) -> dict[str, Any]:
    rng = _rng_for(seed, terminal_id, minute_index)
    for _ in range(second % 17):
        rng.random()
    latency_center = _true_metric("latency_ms", pressure, true_curves)
    error_probability = _true_metric("error_rate", pressure, true_curves)
    latency_jitter = 2.0 + 5.0 * max(0.0, pressure - 1.0)
    latency = max(1.0, float(rng.normal(latency_center, latency_jitter)))
    message_bytes = int(np.clip(rng.lognormal(mean=6.35, sigma=0.42), 60, 2400))
    is_error = bool(rng.random() < error_probability)
    reported_at = minute_start + timedelta(seconds=int(second))
    return {
        "terminal_id": terminal_id,
        "reported_at": format_datetime(reported_at),
        "message_bytes": message_bytes,
        "processing_latency_ms": round(latency, 3),
        "connection_count": connection_count,
        "command_count": command_count,
        "is_error": "true" if is_error else "false",
        "event_status": "online",
        "source": source,
        "ingest_sequence": ingest_sequence,
        "_minute_index": minute_index,
    }


def _add_synthetic_anomalies(
    rows: list[dict[str, Any]],
    *,
    config: dict[str, Any],
    start: Any,
    ingest_sequence: int,
    seed: int,
    gap_minutes: set[int],
    offline_window: dict[str, Any],
) -> tuple[list[dict[str, Any]], int, dict[str, Any]]:
    terminal_count = int(config["generator"]["terminal_count"])
    anomaly_rng = np.random.default_rng(seed + 991)
    all_minutes = [
        index
        for index in range(int(config["window"]["minutes"]))
        if index not in gap_minutes
    ]
    terminal_ids = [f"LT-{index:04d}" for index in range(terminal_count)]

    offline_rows = 2
    for index in range(offline_rows):
        minute_index = int(all_minutes[(17 + index * 23) % len(all_minutes)])
        terminal_id = terminal_ids[(3 + index * 11) % terminal_count]
        minute_start = start + timedelta(minutes=minute_index)
        rng = _rng_for(seed, terminal_id, -1 - index)
        second = int(rng.integers(0, 60))
        rows.append(
            {
                "terminal_id": terminal_id,
                "reported_at": format_datetime(minute_start + timedelta(seconds=second)),
                "message_bytes": int(rng.integers(90, 220)),
                "processing_latency_ms": round(float(rng.normal(50, 4)), 3),
                "connection_count": 0,
                "command_count": 0,
                "is_error": "false",
                "event_status": "offline",
                "source": "offline_status",
                "ingest_sequence": ingest_sequence,
                "_minute_index": minute_index,
            }
        )
        ingest_sequence += 1

    outlier_count = int(config["generator"].get("outlier_rows", 6))
    patterns = [
        {"message_bytes": 999999, "processing_latency_ms": 50},
        {"message_bytes": 100, "processing_latency_ms": 99999},
        {"message_bytes": 120, "processing_latency_ms": 45, "connection_count": 99},
        {"message_bytes": 120, "processing_latency_ms": 45, "command_count": -2},
        {"message_bytes": -1, "processing_latency_ms": 45},
        {"message_bytes": 120, "processing_latency_ms": -5},
    ]
    for index in range(outlier_count):
        minute_index = int(all_minutes[(33 + index * 9) % len(all_minutes)])
        terminal_id = terminal_ids[(index * 7 + 2) % terminal_count]
        minute_start = start + timedelta(minutes=minute_index)
        rng = _rng_for(seed, terminal_id, -100 - index)
        second = int(rng.integers(0, 60))
        row = {
            "terminal_id": terminal_id,
            "reported_at": format_datetime(minute_start + timedelta(seconds=second)),
            "message_bytes": 120,
            "processing_latency_ms": 45,
            "connection_count": 1,
            "command_count": 0,
            "is_error": "false",
            "event_status": "online",
            "source": "synthetic_outlier",
            "ingest_sequence": ingest_sequence,
            "_minute_index": minute_index,
        }
        row.update(patterns[index % len(patterns)])
        rows.append(row)
        ingest_sequence += 1

    backfill_count = int(config["generator"].get("backfill_rows", 10))
    offline_start = int(offline_window["minute_start"])
    offline_end = int(offline_window["minute_end"])
    offline_ids = terminal_ids[
        int(offline_window["terminal_index_start"]) : int(
            offline_window["terminal_index_end"]
        )
        + 1
    ]
    for index in range(backfill_count):
        if not offline_ids:
            break
        minute_index = offline_start + index % max(1, offline_end - offline_start + 1)
        terminal_id = offline_ids[index % len(offline_ids)]
        minute_start = start + timedelta(minutes=minute_index)
        rng = _rng_for(seed, terminal_id, 5000 + index)
        second = int(rng.integers(0, 50))
        pressure = max(
            normalized_envelope("connections", minute_index),
            normalized_envelope("message_rate", minute_index),
            normalized_envelope("command_rate", minute_index),
        )
        true_curves = config["generator"].get("true_curve_parameters", DEFAULT_TRUE_CURVES)
        latency_center = _true_metric("latency_ms", pressure, true_curves)
        rows.append(
            {
                "terminal_id": terminal_id,
                "reported_at": format_datetime(minute_start + timedelta(seconds=second)),
                "message_bytes": int(np.clip(rng.lognormal(6.35, 0.42), 60, 2400)),
                "processing_latency_ms": round(
                    max(1.0, float(rng.normal(latency_center, 3.0))), 3
                ),
                "connection_count": 1,
                "command_count": 0,
                "is_error": "false",
                "event_status": "online",
                "source": "recovery_backfill",
                "ingest_sequence": ingest_sequence,
                "_minute_index": minute_index,
            }
        )
        ingest_sequence += 1

    duplicate_count = int(config["generator"].get("duplicate_rows", 12))
    base_candidates = [
        row for row in rows if row.get("event_status") == "online" and row.get("source") == "synthetic"
    ]
    chosen = anomaly_rng.choice(
        len(base_candidates), size=min(duplicate_count, len(base_candidates)), replace=False
    )
    duplicate_details: list[dict[str, Any]] = []
    for index in chosen:
        original = dict(base_candidates[int(index)])
        duplicate = dict(original)
        duplicate["source"] = "duplicate_arrival"
        duplicate["ingest_sequence"] = ingest_sequence
        rows.append(duplicate)
        duplicate_details.append(
            {
                "terminal_id": duplicate["terminal_id"],
                "reported_at": duplicate["reported_at"],
                "original_ingest_sequence": original["ingest_sequence"],
                "duplicate_ingest_sequence": ingest_sequence,
            }
        )
        ingest_sequence += 1

    expected = {
        "offline_status_rows": offline_rows,
        "outlier_rows": outlier_count,
        "backfill_rows": backfill_count,
        "duplicate_rows": len(chosen),
        "duplicates": duplicate_details,
    }
    return rows, ingest_sequence, expected


def _write_report_stream(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = [
        "terminal_id",
        "reported_at",
        "message_bytes",
        "processing_latency_ms",
        "connection_count",
        "command_count",
        "is_error",
        "event_status",
        "source",
        "ingest_sequence",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(rows, key=lambda row: int(row["ingest_sequence"]))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(ordered)


def _write_minute_series(path: Path, series: list[dict[str, Any]]) -> None:
    fields = [
        "minute_start",
        "report_count",
        "active_terminal_count",
        "connection_count",
        "message_bytes",
        "processing_latency_ms",
        "error_rate",
        "command_count",
        "is_gap",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in series:
            output = dict(row)
            if output["is_gap"]:
                for key in fields[1:-1]:
                    output[key] = ""
            writer.writerow(output)


def _incidents_for_scenario(config: dict[str, Any], start: Any) -> list[dict[str, Any]]:
    scenario = str(config.get("scenario", ""))
    if "low-risk" in scenario:
        return []
    if "medium-risk" in scenario:
        return [
            {
                "incident_id": "INC-001",
                "time": format_datetime(start + timedelta(minutes=58, seconds=41)),
                "severity": "warning",
                "category": "latency",
                "metric": "connections",
                "description": "连接接入处理耗时出现短时告警",
            }
        ]
    return [
        {
            "incident_id": "INC-001",
            "time": format_datetime(start + timedelta(minutes=36, seconds=12)),
            "severity": "warning",
            "category": "queue_backlog",
            "metric": "message_rate",
            "description": "中央上报队列出现短时积压",
        },
        {
            "incident_id": "INC-002",
            "time": format_datetime(start + timedelta(minutes=58, seconds=41)),
            "severity": "critical",
            "category": "latency",
            "metric": "connections",
            "description": "连接接入处理耗时越过告警线",
        },
        {
            "incident_id": "INC-003",
            "time": format_datetime(start + timedelta(minutes=74, seconds=5)),
            "severity": "critical",
            "category": "retransmit",
            "metric": "message_rate",
            "description": "集中上报期间重复到达和补传明显增多",
        },
    ]


def generate_dataset(config: dict[str, Any], data_dir: Path) -> dict[str, Any]:
    """Generate all local input materials and return a manifest."""

    seed = int(config["seed"])
    terminal_count = int(config["generator"]["terminal_count"])
    duration = int(config["window"]["minutes"])
    start = parse_datetime(config["window"]["start"])
    terminal_ids = [f"LT-{index:04d}" for index in range(terminal_count)]
    saturation = {
        key: float(value)
        for key, value in config["generator"]["saturation_truth"].items()
    }
    true_curves = dict(DEFAULT_TRUE_CURVES)
    true_curves.update(config["generator"].get("true_curve_parameters", {}))

    gap_minutes: set[int] = set()
    for begin, end in config["generator"].get("gap_minutes", []):
        gap_minutes.update(range(int(begin), int(end) + 1))

    offline_window = config["generator"]["offline_terminal_window"]
    offline_start = int(offline_window["minute_start"])
    offline_end = int(offline_window["minute_end"])
    offline_ids = set(
        terminal_ids[
            int(offline_window["terminal_index_start"]) : int(
                offline_window["terminal_index_end"]
            )
            + 1
        ]
    )

    rows: list[dict[str, Any]] = []
    ingest_sequence = 1
    minute_expectations: list[dict[str, Any]] = []
    selection_rng = np.random.default_rng(seed)

    for minute_index in range(duration):
        if minute_index in gap_minutes:
            continue
        q = {dimension: normalized_envelope(dimension, minute_index) for dimension in DIMENSIONS}
        pressure = max(q.values())
        minute_start = start + timedelta(minutes=minute_index)
        offline_now = offline_ids if offline_start <= minute_index <= offline_end else set()
        available = [terminal_id for terminal_id in terminal_ids if terminal_id not in offline_now]

        target_connections = max(1, int(round(saturation["connections"] * q["connections"])))
        target_messages = max(1, int(round(saturation["message_rate"] * q["message_rate"])))
        target_commands = max(0, int(round(saturation["command_rate"] * q["command_rate"])))

        active_count = min(len(available), target_connections)
        active_indices = sorted(
            int(value)
            for value in selection_rng.choice(len(available), size=active_count, replace=False)
        )
        active = [available[index] for index in active_indices]
        connection_counts = {terminal_id: 1 for terminal_id in active}
        extra_connections = max(0, target_connections - len(active))
        for terminal_id in active[:extra_connections]:
            connection_counts[terminal_id] += 1

        event_counts = _distribute_events(active, target_messages, 8, selection_rng)
        event_specs: list[tuple[str, int]] = []
        for terminal_id in active:
            count = event_counts.get(terminal_id, 0)
            if count <= 0:
                continue
            rng = _rng_for(seed, terminal_id, minute_index)
            seconds = sorted(
                int(value) for value in rng.choice(60, size=count, replace=False)
            )
            event_specs.extend((terminal_id, second) for second in seconds)

        event_count = len(event_specs)
        command_slots = set(
            int(value)
            for value in selection_rng.choice(event_count, size=min(target_commands, event_count), replace=False)
        ) if event_count else set()

        for event_index, (terminal_id, second) in enumerate(event_specs):
            command_count = 0
            if event_index in command_slots:
                command_count = 1
            row = _make_event(
                terminal_id=terminal_id,
                minute_start=minute_start,
                second=second,
                connection_count=connection_counts[terminal_id],
                command_count=command_count,
                pressure=pressure,
                true_curves=true_curves,
                seed=seed,
                minute_index=minute_index,
                ingest_sequence=ingest_sequence,
            )
            rows.append(row)
            ingest_sequence += 1

        minute_expectations.append(
            {
                "minute_index": minute_index,
                "minute_start": format_datetime(minute_start),
                "normalized_loads": {key: round(value, 6) for key, value in q.items()},
                "pressure": round(pressure, 6),
                "target_loads": {
                    "connections": target_connections,
                    "message_rate": len(event_specs),
                    "command_rate": target_commands,
                },
                "offline_terminal_count": len(offline_now),
            }
        )

    anomaly_start_sequence = ingest_sequence
    rows, ingest_sequence, expected_anomalies = _add_synthetic_anomalies(
        rows,
        config=config,
        start=start,
        ingest_sequence=ingest_sequence,
        seed=seed,
        gap_minutes=gap_minutes,
        offline_window=offline_window,
    )

    report_path = data_dir / "report_stream.csv"
    _write_report_stream(report_path, rows)
    aggregate = aggregate_reports(config, report_path, None)
    minute_series_path = data_dir / "minute_series.csv"
    _write_minute_series(minute_series_path, aggregate["minute_series"])

    incidents = _incidents_for_scenario(config, start)
    write_json(data_dir / "incidents.json", incidents)
    write_json(data_dir / "instance_spec.json", config["instance_spec"])
    write_json(data_dir / "config_snapshot.json", config)

    truth = {
        "schema_version": "1.0",
        "seed": seed,
        "scenario": config.get("scenario"),
        "generator": {
            "terminal_count": terminal_count,
            "duration_minutes": duration,
            "gap_minutes": sorted(gap_minutes),
            "gap_minute_ranges": [
                {
                    "start": format_datetime(start + timedelta(minutes=begin)),
                    "end": format_datetime(start + timedelta(minutes=end)),
                }
                for begin, end in config["generator"].get("gap_minutes", [])
            ],
            "dimension_gap_windows": dimension_gap_minutes(config),
            "offline_window": offline_window,
            "expected_anomalies": expected_anomalies,
        },
        "saturation_points": {
            dimension: {
                "value": saturation[dimension],
                "unit": {
                    "connections": "connections",
                    "message_rate": "messages/min",
                    "command_rate": "commands/min",
                }[dimension],
                "saturation_minute_index": saturation_crossing(dimension),
                "saturation_time": format_datetime(
                    start + timedelta(minutes=saturation_crossing(dimension) or 0)
                )
                if saturation_crossing(dimension) is not None
                else None,
                "definition": "normalized load reaches 1.0 at the continuous exponential knee",
            }
            for dimension in DIMENSIONS
        },
        "true_curve_parameters": true_curves,
        "minute_expectations": minute_expectations,
        "notes": [
            "Saturation truth is embedded by the generator and must not be used by fitting.",
            "The minute gap windows intentionally deprive some candidate knees of observations.",
            "Recovery backfill rows arrive out of order; exact duplicate arrivals are merged.",
        ],
    }
    write_json(data_dir / "ground_truth.json", truth)
    write_json(
        data_dir / "dimension_telemetry_gaps.json",
        {
            "schema_version": "1.0",
            "description": "Per-dimension telemetry gaps; raw events remain present for other dimensions.",
            "gaps": dimension_gap_minutes(config),
        },
    )

    dataset_manifest = {
        "schema_version": "1.0",
        "seed": seed,
        "scenario": config.get("scenario"),
        "start": config["window"]["start"],
        "minutes": duration,
        "current_time": config["window"]["current_time"],
        "files": {
            "report_stream": str(report_path),
            "minute_series": str(minute_series_path),
            "instance_spec": str(data_dir / "instance_spec.json"),
            "incidents": str(data_dir / "incidents.json"),
            "ground_truth": str(data_dir / "ground_truth.json"),
            "dimension_telemetry_gaps": str(data_dir / "dimension_telemetry_gaps.json"),
            "config_snapshot": str(data_dir / "config_snapshot.json"),
        },
        "fingerprints": {
            "config": sha256_json(config),
            "report_stream": hashlib.sha256(report_path.read_bytes()).hexdigest(),
        },
        "row_count": len(rows),
        "expected_anomalies": expected_anomalies,
    }
    write_json(data_dir / "dataset_manifest.json", rounded(dataset_manifest))
    return dataset_manifest

