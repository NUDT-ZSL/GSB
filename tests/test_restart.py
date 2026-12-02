from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

from gate_wheel.engine import TimeWheelEngine
from gate_wheel.generator import canonical_json_bytes, generate_files
from gate_wheel.loader import load_bundle
from gate_wheel.storage import StateStore

from .conftest import read_json


def run_until(workspace: Path, until: int | None = None) -> dict:
    config, events = load_bundle(
        workspace / "wheel_spec.json", workspace / "event_stream.json"
    )
    with StateStore.open(workspace / "state.db", config) as store:
        engine = TimeWheelEngine(store, config, events)
        engine.run(until)
        return store.build_trace()


def append_interruption_events(path: Path) -> None:
    raw = read_json(path)
    raw["events"].extend(
        [
            {
                "event_id": "EVT-0011",
                "event_type": "OVERLIMIT",
                "event_order": 11,
                "logical_minute": 35,
                "station_id": "S06",
                "sensor_id": "WL-01",
                "alarm_id": "ALM-0009",
                "threshold_m": 3.4,
                "reading_m": 3.9,
                "delay_minutes": 10,
            },
            {
                "event_id": "EVT-0012",
                "event_type": "CANCEL",
                "event_order": 12,
                "logical_minute": 40,
                "station_id": "S06",
                "sensor_id": "WL-01",
                "target_alarm_id": "ALM-0009",
                "reason": "recovery",
                "reading_m": 3.1,
            },
        ]
    )
    path.write_bytes(canonical_json_bytes(raw))


def comparable(trace: dict) -> dict:
    return {
        "insertions": trace["insertions"],
        "steps": trace["steps"],
        "judgments": trace["judgments"],
        "deliveries": trace["deliveries"],
        "cancellations": trace["cancellations"],
        "final_state": trace["final_state"],
        "summary": trace["summary"],
    }


def test_restart_at_tick_boundary_matches_one_shot(tmp_path: Path) -> None:
    one_shot = tmp_path / "one-shot"
    generate_files(one_shot, 20261203)
    expected = run_until(one_shot)

    split = tmp_path / "split"
    generate_files(split, 20261203)
    first = run_until(split, 15)
    assert first["final_state"] == {
        "current_minute": 15,
        "pointer": 3,
        "expected_pointer": 3,
    }
    resumed = run_until(split)
    assert resumed["resume"]["resumed"] is True
    assert resumed["resume"]["from_logical_minute"] == 15
    assert resumed["resume"]["from_pointer"] == 3
    assert resumed["resume"]["first_step"]["traversed_slots"] == [4]
    assert "next scan time=20" in resumed["resume"]["slot_basis"]
    assert comparable(resumed) == comparable(expected)


def test_repeated_noop_run_keeps_last_meaningful_resume(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    generate_files(workspace, 20261203)
    run_until(workspace, 15)
    resumed = run_until(workspace)
    first_resume = deepcopy(resumed["resume"])
    repeated = run_until(workspace)
    assert repeated["resume"] == first_resume
    assert repeated["summary"] == resumed["summary"]


def test_new_events_during_interruption_resume_identically(tmp_path: Path) -> None:
    baseline_ws = tmp_path / "baseline"
    generate_files(baseline_ws, 20261203)
    append_interruption_events(baseline_ws / "event_stream.json")
    baseline = run_until(baseline_ws)

    split_ws = tmp_path / "split"
    generate_files(split_ws, 20261203)
    run_until(split_ws, 15)
    append_interruption_events(split_ws / "event_stream.json")
    resumed = run_until(split_ws)

    assert comparable(resumed) == comparable(baseline)
    assert resumed["resume"]["from_logical_minute"] == 15
    assert resumed["resume"]["unprocessed_event_ids"] == [
        "EVT-0009",
        "EVT-0010",
        "EVT-0011",
        "EVT-0012",
    ]
    canceled = [item["alarm_id"] for item in resumed["cancellations"]]
    assert canceled == ["ALM-0004", "ALM-0002", "ALM-0009"]
    assert "ALM-0009" not in {
        item["alarm_id"] for item in resumed["deliveries"]
    }


def test_reprocessed_event_fingerprint_mismatch_is_rejected(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    generate_files(workspace, 20261203)
    run_until(workspace, 15)
    raw = read_json(workspace / "event_stream.json")
    target = next(item for item in raw["events"] if item["event_id"] == "EVT-0001")
    target["reading_m"] = round(target["reading_m"] + 0.01, 2)
    (workspace / "event_stream.json").write_bytes(canonical_json_bytes(raw))

    from gate_wheel.errors import GateWheelError
    import pytest

    with pytest.raises(GateWheelError) as caught:
        run_until(workspace)
    assert caught.value.code == "E_EVENT"
    assert caught.value.diagnostics[0].field == "fingerprint"

