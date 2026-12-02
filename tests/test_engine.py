from __future__ import annotations

import shutil
from pathlib import Path

from gate_wheel.engine import TimeWheelEngine
from gate_wheel.loader import load_bundle
from gate_wheel.storage import StateStore

from .conftest import read_json


def run_sample(workspace: Path, until: int | None = None):
    config, events = load_bundle(
        workspace / "wheel_spec.json", workspace / "event_stream.json"
    )
    with StateStore.open(workspace / "state.db", config) as store:
        engine = TimeWheelEngine(store, config, events)
        engine.run(until)
        return store.build_trace()


def test_manual_formula_and_fixed_due_time(sample_workspace: Path) -> None:
    trace = run_sample(sample_workspace)
    insertions = {item["alarm_id"]: item for item in trace["insertions"]}

    expected = {
        "ALM-0001": (10, 2, 0),
        "ALM-0002": (20, 4, 0),
        "ALM-0003": (45, 1, 1),
        "ALM-0004": (10, 2, 0),
        "ALM-0005": (5, 1, 0),
        "ALM-0006": (20, 4, 0),
        "ALM-0007": (45, 1, 0),
        "ALM-0008": (85, 1, 1),
    }
    for alarm_id, (due, slot, rounds) in expected.items():
        item = insertions[alarm_id]
        assert (item["due_minute"], item["slot"], item["rounds"]) == (
            due,
            slot,
            rounds,
        )
        assert "rounds=floor" in item["formula"]


def test_same_slot_cross_rotation_and_delivery_order(sample_workspace: Path) -> None:
    trace = run_sample(sample_workspace)
    deliveries = [
        (item["alarm_id"], item["delivery_minute"], item["insert_seq"])
        for item in trace["deliveries"]
    ]
    assert deliveries == [
        ("ALM-0005", 5, 5),
        ("ALM-0001", 10, 1),
        ("ALM-0006", 20, 6),
        ("ALM-0003", 45, 3),
        ("ALM-0007", 45, 7),
        ("ALM-0008", 85, 8),
    ]
    for delivery in trace["deliveries"]:
        assert delivery["delivery_minute"] == delivery["due_minute"]

    rounds = [
        item
        for item in trace["judgments"]
        if item["outcome"] == "ROUNDS_REMAIN"
    ]
    assert [(item["alarm_id"], item["scan_minute"], item["rounds_before"], item["rounds_after"]) for item in rounds] == [
        ("ALM-0003", 5, 1, 0),
        ("ALM-0008", 45, 1, 0),
    ]

    # t=5: same slot 1, A5 is due immediately while A3 must survive one rotation.
    tick_t5 = trace["steps"][0]["ticks"][0]
    assert tick_t5["slot"] == 1
    assert [item["alarm_id"] for item in tick_t5["candidates"]] == [
        "ALM-0005",
        "ALM-0003",
    ]
    assert [item["outcome"] for item in tick_t5["judgments"]] == [
        "DELIVERED",
        "ROUNDS_REMAIN",
    ]


def test_multi_tick_step_visits_every_slot_in_order(sample_workspace: Path) -> None:
    trace = run_sample(sample_workspace)
    long_step = next(step for step in trace["steps"] if step["seq"] == 6)
    assert long_step["from_minute"] == 45
    assert long_step["to_minute"] == 85
    assert long_step["traversed_slots"] == [2, 3, 4, 5, 6, 7, 0, 1]
    assert [tick["scan_minute"] for tick in long_step["ticks"]] == [
        50,
        55,
        60,
        65,
        70,
        75,
        80,
        85,
    ]


def test_cancellations_filtered_and_do_not_move_other_due_times(
    sample_workspace: Path,
) -> None:
    trace = run_sample(sample_workspace)
    canceled = [item["alarm_id"] for item in trace["cancellations"]]
    assert canceled == ["ALM-0004", "ALM-0002"]
    deliver_ids = {item["alarm_id"] for item in trace["deliveries"]}
    assert deliver_ids.isdisjoint(canceled)

    canceled_filters = [
        item
        for item in trace["judgments"]
        if item["outcome"] == "CANCELED_FILTERED"
    ]
    assert [(item["alarm_id"], item["scan_minute"]) for item in canceled_filters] == [
        ("ALM-0004", 10),
        ("ALM-0002", 20),
    ]


def test_cancellation_matches_no_cancel_baseline_for_remaining_messages(
    sample_workspace: Path,
    tmp_path: Path,
) -> None:
    with_cancel = run_sample(sample_workspace)

    raw = read_json(sample_workspace / "event_stream.json")
    raw["events"] = [
        event for event in raw["events"] if event["event_type"] != "CANCEL"
    ]
    from gate_wheel.generator import canonical_json_bytes

    baseline_workspace = tmp_path / "no-cancel"
    baseline_workspace.mkdir()
    shutil.copy(sample_workspace / "wheel_spec.json", baseline_workspace)
    (baseline_workspace / "event_stream.json").write_bytes(
        canonical_json_bytes(raw)
    )
    baseline = run_sample(baseline_workspace)

    canceled_ids = {item["alarm_id"] for item in with_cancel["cancellations"]}
    filtered = [
        (item["alarm_id"], item["delivery_minute"], item["insert_seq"])
        for item in with_cancel["deliveries"]
        if item["alarm_id"] not in canceled_ids
    ]
    without_canceled = [
        (item["alarm_id"], item["delivery_minute"], item["insert_seq"])
        for item in baseline["deliveries"]
        if item["alarm_id"] not in canceled_ids
    ]
    assert filtered == without_canceled
    with_cancel_insertions = [
        (item["alarm_id"], item["due_minute"], item["slot"], item["rounds"])
        for item in with_cancel["insertions"]
        if item["alarm_id"] not in canceled_ids
    ]
    baseline_insertions = [
        (item["alarm_id"], item["due_minute"], item["slot"], item["rounds"])
        for item in baseline["insertions"]
        if item["alarm_id"] not in canceled_ids
    ]
    assert with_cancel_insertions == baseline_insertions


def test_verification_invariants_pass(sample_workspace: Path) -> None:
    trace = run_sample(sample_workspace)
    assert trace["verification"]["ok"] is True
    assert trace["summary"] == {
        "processed_events": 10,
        "insertions": 8,
        "steps": 6,
        "judgments": 10,
        "deliveries": 6,
        "cancellations": 2,
        "pending": 0,
        "delivered": 6,
        "canceled": 2,
        "active_slot_messages": 0,
    }

