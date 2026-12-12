from __future__ import annotations

import json
from pathlib import Path

import pytest

from delivery_kernel.auditor import audit_run
from delivery_kernel.generator import generate_workload
from delivery_kernel.model import GroupConfig, bounded_weighted_allocation
from delivery_kernel.kernel import run_kernel


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in rows) + "\n",
        encoding="utf-8",
    )


def test_weighted_allocation_respects_bounds_and_sum() -> None:
    groups = [
        GroupConfig("a", weight=5, quota_min=2, quota_max=10),
        GroupConfig("b", weight=3, quota_min=1, quota_max=8),
        GroupConfig("c", weight=2, quota_min=0, quota_max=4),
    ]
    allocation = bounded_weighted_allocation(20, groups)
    assert sum(allocation.values()) <= 20
    assert allocation["a"] >= 2 and allocation["a"] <= 10
    assert allocation["b"] >= 1 and allocation["b"] <= 8
    assert allocation["c"] <= 4
    assert allocation["a"] > allocation["b"] > allocation["c"]


def test_smoke_demo_end_to_end_invariants(tmp_path: Path) -> None:
    data = tmp_path / "data"
    out = tmp_path / "out"
    generation = generate_workload(data, scale="smoke", seed=7)
    summary = run_kernel(data, out, keep_state_db=False)
    report = audit_run(out, data)
    assert generation["arrivals"] > 0
    assert summary["counts"]["arrival_records_counted"] > 0
    assert report["core_passed"] is True
    assert report["counts"]["curve_mismatch_moments"] == 0
    assert report["counts"]["debt_mismatch_group_rounds"] == 0
    assert report["counts"]["starvation_windows"] == 0
    assert report["counts"]["missing_heartbeats"] == 0
    assert report["counts"]["stale_heartbeats_over_15s"] == 0
    assert report["counts"]["cross_partition_duplicate_messages"] == 0
    assert report["combinations"]["fast_512m_p95_800"]["pass"] is True


def test_rollback_reconciliation_dedup_and_partition_isolation(tmp_path: Path) -> None:
    data = tmp_path / "input"
    out = tmp_path / "output"
    data.mkdir()
    (data / "delivery_config.json").write_text(
        json.dumps(
            {
                "time_unit": "ms",
                "round_interval_ms": 100,
                "timeline_interval_ms": 1000,
                "total_slots": 20,
                "policy_mode": "fair",
                "retry_delay_ms": 100,
            }
        ),
        encoding="utf-8",
    )
    (data / "groups.json").write_text(
        json.dumps(
            {
                "groups": [
                    {"group_id": "g1", "weight": 5, "quota_min": 1, "quota_max": 20, "threshold": 100000, "partitions": ["p0", "p1"]},
                    {"group_id": "g2", "weight": 3, "quota_min": 1, "quota_max": 20, "threshold": 100000, "partitions": ["p0"]},
                    {"group_id": "g3", "weight": 2, "quota_min": 1, "quota_max": 20, "threshold": 100000, "partitions": ["p0"]},
                ]
            }
        ),
        encoding="utf-8",
    )
    arrivals: list[dict] = []
    for offset in range(1, 9):
        arrivals.append({
            "message_id": f"g1-p0-{offset}", "group_id": "g1", "partition": "p0",
            "offset": offset, "timestamp": 0,
            "message_type": "frame_event", "priority": 90,
        })
    arrivals.append({"message_id": "g1-p1-1", "group_id": "g1", "partition": "p1", "offset": 1, "timestamp": 0, "message_type": "frame_event"})
    arrivals.append({"message_id": "g1-p0-hb", "group_id": "g1", "partition": "p0", "offset": 9, "timestamp": 0, "message_type": "heartbeat"})
    arrivals.append({"message_id": "g2-p0-hb", "group_id": "g2", "partition": "p0", "offset": 1, "timestamp": 0, "message_type": "heartbeat"})
    arrivals.append({"message_id": "g3-p0-hb", "group_id": "g3", "partition": "p0", "offset": 1, "timestamp": 0, "message_type": "heartbeat"})
    write_jsonl(data / "arrivals.jsonl", arrivals)

    events: list[dict] = [
        {"event_type": "ack", "result": "ack", "time_ms": 200, "group_id": "g2", "partition": "p0", "offset": 1, "message_id": "g2-p0-hb"},
        {"event_type": "ack", "result": "ack", "time_ms": 200, "group_id": "g3", "partition": "p0", "offset": 1, "message_id": "g3-p0-hb"},
        {"event_type": "ack", "result": "ack", "time_ms": 200, "group_id": "g1", "partition": "p0", "offset": 9, "message_id": "g1-p0-hb"},
    ]
    for offset in range(1, 6):
        events.append({"event_type": "ack", "result": "ack", "time_ms": 300, "group_id": "g1", "partition": "p0", "offset": offset, "message_id": f"g1-p0-{offset}"})
    events.append({"event_type": "ack", "result": "ack", "time_ms": 400, "group_id": "g1", "partition": "p1", "offset": 1, "message_id": "g1-p1-1"})
    events.append({
        "event_type": "rollback", "result": "rollback", "time_ms": 600,
        "group_id": "g1", "partition": "p0", "from_offset": 5, "to_offset": 3,
    })
    for offset in (4, 5, 9):
        events.append({"event_type": "ack", "result": "ack", "time_ms": 800, "group_id": "g1", "partition": "p0", "offset": offset, "message_id": f"g1-p0-{offset}" if offset != 9 else "g1-p0-hb"})
    events.append({"event_type": "ack", "result": "ack", "time_ms": 900, "group_id": "g1", "partition": "p0", "offset": 1, "message_id": "g1-p0-1"})
    write_jsonl(data / "confirmation_events.jsonl", events)

    run_kernel(data, out, keep_state_db=False)
    report = audit_run(out, data)
    assert report["core_passed"] is True
    assert report["counts"]["curve_mismatch_moments"] == 0
    assert report["counts"]["debt_mismatch_group_rounds"] == 0
    assert report["counts"]["missing_heartbeats"] == 0
    assert report["counts"]["cross_partition_duplicate_messages"] == 0
    assert report["rollback"]["rollback_records"] == 1
    assert report["rollback"]["inconsistent_groups"] == 0
    rollback_rows = [json.loads(line) for line in (out / "rollback_reconciliation.jsonl").read_text().splitlines()]
    assert rollback_rows[0]["reopened_sites"] == 3
    assert rollback_rows[0]["dedup_backlog_adjustments"] == 3
    curve = list(csv_rows(out / "backlog_curve.csv"))
    p0_g1 = [row for row in curve if row["group_id"] == "g1" and row["partition"] == "p0" and row["time_ms"] == "900"][0]
    assert p0_g1["backlog"] == "3"
    p1_g1 = [row for row in curve if row["group_id"] == "g1" and row["partition"] == "p1" and row["time_ms"] == "900"][0]
    assert p1_g1["backlog"] == "0"


def csv_rows(path: Path):
    import csv

    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))
