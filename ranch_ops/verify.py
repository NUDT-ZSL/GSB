"""Independent reference checks for a generated snapshot.

This module deliberately re-reads the raw JSONL inputs and recomputes probe
buckets, event windows, and transitions without calling the analysis pipeline.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .config import (
    BANDWIDTH_DEGRADED_MBPS,
    CONSECUTIVE_FAILURE_THRESHOLD,
    EVENT_WINDOW_TICKS,
    LATENCY_DEGRADED_MS,
    LINK_DEGRADED,
    LINK_DOWN,
    LINK_NORMAL,
    LOSS_DEGRADED_PCT,
    STATE_WINDOW_BUCKETS,
)
from .util import nearest_rank, rounded


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _bucket(probes: list[dict[str, Any]]) -> dict[tuple[str, int], list[dict[str, Any]]]:
    groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in probes:
        if row.get("success") not in (0, 1):
            continue
        key = (str(row["link_id"]), int(row["logical_time"]))
        groups.setdefault(key, []).append(row)
    for rows in groups.values():
        rows.sort(key=lambda row: str(row["sample_id"]))
    return groups


def _reference_states(probes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    groups = _bucket(probes)
    by_link: dict[str, list[tuple[int, list[dict[str, Any]]]]] = {}
    for (link_id, tick), rows in groups.items():
        by_link.setdefault(link_id, []).append((tick, rows))
    states: list[dict[str, Any]] = []
    transitions: list[dict[str, Any]] = []
    for link_id in sorted(by_link):
        buckets = sorted(by_link[link_id], key=lambda item: item[0])
        previous = "unknown"
        for index, (tick, current_rows) in enumerate(buckets):
            window = buckets[max(0, index - STATE_WINDOW_BUCKETS + 1) : index + 1]
            samples = [row for _, rows in window for row in rows]
            successful = [row for row in samples if row["success"] == 1]
            failed = [row for row in samples if row["success"] != 1]
            loss = rounded(len(failed) / len(samples) * 100.0) if samples else None
            latency = nearest_rank(
                (row["rtt_ms"] for row in successful if row.get("rtt_ms") is not None),
                95,
            )
            bandwidth = nearest_rank(
                (
                    row["bandwidth_mbps"]
                    for row in successful
                    if row.get("bandwidth_mbps") is not None
                ),
                5,
            )
            consecutive = 0
            for _, rows in reversed(window):
                if all(row["success"] != 1 for row in rows):
                    consecutive += 1
                else:
                    break
            if consecutive >= CONSECUTIVE_FAILURE_THRESHOLD:
                state = LINK_DOWN
                reason = "consecutive_failure_threshold"
            elif (
                loss is not None
                and loss >= 80.0
                and latency is not None
                and latency >= 450.0
            ):
                state = LINK_DOWN
                reason = "loss_and_latency_down_threshold"
            elif (
                (loss is not None and loss >= LOSS_DEGRADED_PCT)
                or (latency is not None and latency >= LATENCY_DEGRADED_MS)
                or (
                    bandwidth is not None
                    and bandwidth <= BANDWIDTH_DEGRADED_MBPS
                )
            ):
                state = LINK_DEGRADED
                if latency is not None and latency >= LATENCY_DEGRADED_MS:
                    reason = "latency_quantile_threshold"
                elif loss is not None and loss >= LOSS_DEGRADED_PCT:
                    reason = "loss_threshold"
                else:
                    reason = "bandwidth_threshold"
            else:
                state = LINK_NORMAL
                reason = "healthy"
            states.append(
                {
                    "link_id": link_id,
                    "logical_time": tick,
                    "window_start": window[0][0],
                    "window_end": tick,
                    "sample_count": len(samples),
                    "loss_pct": loss,
                    "latency_p95_ms": latency,
                    "bandwidth_p05_mbps": bandwidth,
                    "consecutive_failures": consecutive,
                    "state": state,
                    "trigger_reason": reason,
                }
            )
            if state != previous:
                transitions.append(
                    {
                        "link_id": link_id,
                        "logical_time": tick,
                        "from_state": previous,
                        "to_state": state,
                        "reason": reason,
                    }
                )
            previous = state
    return states, transitions


def _reference_measurements(
    events: list[dict[str, Any]],
    probes: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    groups = _bucket(probes)
    by_link: dict[str, list[tuple[int, list[dict[str, Any]]]]] = {}
    for (link_id, tick), rows in groups.items():
        by_link.setdefault(link_id, []).append((tick, rows))
    for rows in by_link.values():
        rows.sort(key=lambda item: item[0])

    measurements: dict[str, dict[str, Any]] = {}
    required = (
        "event_id",
        "individual_id",
        "barn_id",
        "feed_batch_id",
        "planned_at",
        "started_at",
        "ended_at",
        "reader_device_id",
        "feeder_device_id",
        "link_id",
    )
    for event in events:
        if any(
            key not in event or event[key] is None or event[key] == ""
            for key in required
        ):
            continue
        start = int(event["started_at"])
        link_id = str(event["link_id"])
        rows = [
            row
            for tick, bucket_rows in by_link.get(link_id, [])
            if start - EVENT_WINDOW_TICKS <= tick <= start
            for row in bucket_rows
        ]
        rows.sort(key=lambda row: (int(row["logical_time"]), str(row["sample_id"])))
        successful = [row for row in rows if row["success"] == 1]
        failed = [row for row in rows if row["success"] != 1]
        measurements[str(event["event_id"])] = {
            "window_start": start - EVENT_WINDOW_TICKS,
            "window_end": start,
            "sample_count": len(rows),
            "successful_samples": len(successful),
            "failed_samples": len(failed),
            "loss_pct": rounded(len(failed) / len(rows) * 100.0) if rows else None,
            "latency_p95_ms": nearest_rank(
                (row["rtt_ms"] for row in successful if row.get("rtt_ms") is not None),
                95,
            ),
            "bandwidth_p05_mbps": nearest_rank(
                (
                    row["bandwidth_mbps"]
                    for row in successful
                    if row.get("bandwidth_mbps") is not None
                ),
                5,
            ),
        }
    return measurements


def verify_snapshot(
    db_path: str | Path,
    topology_path: str | Path,
    samples_dir: str | Path,
) -> dict[str, Any]:
    db_path = Path(db_path)
    samples_dir = Path(samples_dir)
    probes = _read_jsonl(samples_dir / "probe_samples.jsonl")
    events = _read_jsonl(samples_dir / "feeding_events.jsonl")
    reference_states, reference_transitions = _reference_states(probes)
    reference_measurements = _reference_measurements(events, probes)

    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    failures: list[str] = []
    checks = 0
    try:
        actual_states = {
            (row["link_id"], row["logical_time"]): row
            for row in connection.execute(
                "SELECT link_id, logical_time, window_start, window_end, "
                "sample_count, loss_pct, latency_p95_ms, bandwidth_p05_mbps, "
                "consecutive_failures, state, trigger_reason FROM link_states"
            )
        }
        expected_keys = {
            (row["link_id"], row["logical_time"]) for row in reference_states
        }
        if set(actual_states) != expected_keys:
            failures.append(
                "link_states key set differs from independent reference"
            )
        for expected in reference_states:
            checks += 1
            key = (expected["link_id"], expected["logical_time"])
            actual = actual_states.get(key)
            if actual is None:
                failures.append(f"missing link state {key}")
                continue
            for field in (
                "window_start",
                "window_end",
                "sample_count",
                "loss_pct",
                "latency_p95_ms",
                "bandwidth_p05_mbps",
                "consecutive_failures",
                "state",
                "trigger_reason",
            ):
                if actual[field] != expected[field]:
                    failures.append(
                        f"link state {key} field {field}: "
                        f"{actual[field]!r} != {expected[field]!r}"
                    )

        actual_transitions = [
            dict(row)
            for row in connection.execute(
                "SELECT link_id, logical_time, from_state, to_state, reason "
                "FROM link_transitions ORDER BY link_id, logical_time"
            )
        ]
        checks += 1
        if actual_transitions != reference_transitions:
            failures.append(
                "link_transitions differ from independent reference"
            )

        actual_measurements = {
            row["event_id"]: row
            for row in connection.execute(
                "SELECT event_id, window_start, window_end, sample_count, "
                "successful_samples, failed_samples, loss_pct, latency_p95_ms, "
                "bandwidth_p05_mbps FROM event_measurements"
            )
        }
        for event_id, expected in reference_measurements.items():
            checks += 1
            actual = actual_measurements.get(event_id)
            if actual is None:
                failures.append(f"missing event measurement {event_id}")
                continue
            for field, value in expected.items():
                if actual[field] != value:
                    failures.append(
                        f"event measurement {event_id} field {field}: "
                        f"{actual[field]!r} != {value!r}"
                    )

        # Classify from independent, coarse signals. Data contradictions take
        # precedence; otherwise link state and heartbeat evidence decide.
        rows = connection.execute(
            "SELECT e.event_id, e.barn_id, e.started_at, e.reader_device_id, "
            "e.feeder_device_id, e.issue_codes_json, m.link_state, "
            "a.fault_type FROM feeding_events e "
            "JOIN event_measurements m ON m.event_id = e.event_id "
            "JOIN event_attributions a ON a.event_id = e.event_id "
            "WHERE e.processable = 1"
        ).fetchall()
        for row in rows:
            codes = set(json.loads(row["issue_codes_json"]))
            if codes & {
                "E_BARN_CONFLICT",
                "E_TIME_ORDER",
                "E_REQUIRED_FIELD",
            }:
                expected_fault = "DATA_ANOMALY"
            elif row["link_state"] in {"down", "degraded"}:
                expected_fault = "NETWORK_INTERRUPTION"
            elif "E_IDENTITY_MISSING" in codes:
                adjacent_gaps = []
                for device_id in (row["reader_device_id"], row["feeder_device_id"]):
                    heartbeat = connection.execute(
                        "SELECT MAX(logical_time) FROM device_heartbeats "
                        "WHERE device_id = ? AND status = 'online' "
                        "AND logical_time <= ? AND valid = 1",
                        (device_id, row["started_at"]),
                    ).fetchone()[0]
                    gap = (
                        int(row["started_at"]) - int(heartbeat)
                        if heartbeat is not None
                        else 10**9
                    )
                    adjacent_gaps.append(gap)
                expected_fault = (
                    "DEVICE_FAILURE"
                    if max(adjacent_gaps) >= 15
                    else "DATA_ANOMALY"
                )
            else:
                continue
            checks += 1
            if row["fault_type"] != expected_fault:
                failures.append(
                    f"event {row['event_id']} fault {row['fault_type']} "
                    f"!= reference {expected_fault}"
                )

        # Every propagated barn must equal the event's own verified barn.
        bad_impacts = connection.execute(
            "SELECT i.event_id, i.barn_id, e.barn_id AS event_barn "
            "FROM event_affected_entities i "
            "JOIN feeding_events e ON e.event_id = i.event_id "
            "WHERE i.entity_type = 'barn' AND i.barn_id != e.barn_id"
        ).fetchall()
        checks += 1
        if bad_impacts:
            failures.append(
                "impact propagation crossed into a non-event barn: "
                + repr([dict(row) for row in bad_impacts])
            )

        # Invalid topology rows must never contribute impact.
        cross_conflicts = connection.execute(
            "SELECT i.event_id, i.entity_type, i.entity_id, i.barn_id "
            "FROM event_affected_entities i "
            "LEFT JOIN individuals d "
            "ON i.entity_type = 'individual' AND d.individual_id = i.entity_id "
            "LEFT JOIN devices v "
            "ON i.entity_type = 'device' AND v.device_id = i.entity_id "
            "LEFT JOIN links l "
            "ON i.entity_type = 'link' AND l.link_id = i.entity_id "
            "WHERE (i.entity_type = 'individual' AND d.usable = 0) "
            "OR (i.entity_type = 'device' AND v.usable = 0) "
            "OR (i.entity_type = 'link' AND l.usable = 0)"
        ).fetchall()
        checks += 1
        if cross_conflicts:
            failures.append(
                "unusable topology rows leaked into impacts: "
                + repr([dict(row) for row in cross_conflicts])
            )
    finally:
        connection.close()

    return {
        "ok": not failures,
        "checks": checks,
        "failures": failures,
        "reference_link_states": len(reference_states),
        "reference_transitions": len(reference_transitions),
        "reference_event_measurements": len(reference_measurements),
    }
