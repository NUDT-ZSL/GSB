from __future__ import annotations

import json
from pathlib import Path

import pytest

from gate_wheel.errors import GateWheelError
from gate_wheel.loader import load_bundle, parse_config, parse_events

from .conftest import read_json, run_cli, write_json


def base_spec() -> dict:
    return {
        "slots": 8,
        "tick_minutes": 5,
        "start_minute": 0,
        "initial_pointer": 0,
    }


def alarm(
    event_id: str,
    alarm_id: str,
    minute: int,
    delay: int = 10,
    station: str = "S01",
    sensor: str = "WL-01",
) -> dict:
    return {
        "event_id": event_id,
        "event_type": "OVERLIMIT",
        "logical_minute": minute,
        "station_id": station,
        "sensor_id": sensor,
        "alarm_id": alarm_id,
        "threshold_m": 3.0,
        "reading_m": 3.5,
        "delay_minutes": delay,
    }


def test_config_rejects_non_positive_slots_and_tick() -> None:
    with pytest.raises(GateWheelError) as caught:
        parse_config({"slots": 0, "tick_minutes": -5})
    assert caught.value.code == "E_CONFIG"
    fields = {item.field for item in caught.value.diagnostics}
    assert {"slots", "tick_minutes"}.issubset(fields)


def test_initial_pointer_is_derived_when_omitted() -> None:
    config = parse_config(
        {"slots": 8, "tick_minutes": 5, "start_minute": 15}
    )
    assert config.initial_pointer == 3


def test_delay_must_be_tick_multiple() -> None:
    raw = {"events": [alarm("EVT-1", "ALM-1", 0, delay=7)]}
    with pytest.raises(GateWheelError) as caught:
        parse_events(raw, parse_config(base_spec()))
    assert caught.value.code == "E_EVENT"
    diagnostic = caught.value.diagnostics[0]
    assert diagnostic.event_id == "EVT-1"
    assert diagnostic.field == "delay_minutes"


def test_events_must_be_monotonic() -> None:
    raw = {
        "events": [
            alarm("EVT-1", "ALM-1", 10),
            alarm("EVT-2", "ALM-2", 5),
        ]
    }
    with pytest.raises(GateWheelError) as caught:
        parse_events(raw, parse_config(base_spec()))
    assert caught.value.code == "E_EVENT"
    assert any(item.event_id == "EVT-2" for item in caught.value.diagnostics)
    assert any(item.field == "logical_minute" for item in caught.value.diagnostics)


def test_missing_cancel_reference_is_structured_event_error() -> None:
    raw = {
        "events": [
            {
                "event_id": "EVT-2",
                "event_type": "CANCEL",
                "logical_minute": 5,
                "station_id": "S01",
                "sensor_id": "WL-01",
                "target_alarm_id": "ALM-MISSING",
            }
        ]
    }
    with pytest.raises(GateWheelError) as caught:
        parse_events(raw, parse_config(base_spec()))
    assert caught.value.code == "E_EVENT"
    diagnostic = caught.value.diagnostics[0]
    assert diagnostic.event_id == "EVT-2"
    assert diagnostic.field == "target_alarm_id"


def test_cancel_must_be_same_station_point_and_before_due() -> None:
    raw = {
        "events": [
            alarm("EVT-1", "ALM-1", 0, delay=10),
            {
                "event_id": "EVT-2",
                "event_type": "CANCEL",
                "logical_minute": 5,
                "station_id": "S99",
                "sensor_id": "WL-99",
                "target_alarm_id": "ALM-1",
            },
            {
                "event_id": "EVT-3",
                "event_type": "CANCEL",
                "logical_minute": 15,
                "station_id": "S01",
                "sensor_id": "WL-01",
                "target_alarm_id": "ALM-1",
            },
        ]
    }
    with pytest.raises(GateWheelError) as caught:
        parse_events(raw, parse_config(base_spec()))
    messages = " ".join(item.message for item in caught.value.diagnostics)
    assert "同一闸站同测点" in messages
    assert "到期逻辑时刻之前" in messages


def test_cli_writes_e_config_to_stderr_and_diagnostics(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    write_json(workspace / "wheel_spec.json", {"slots": 0, "tick_minutes": 0})
    write_json(workspace / "event_stream.json", {"events": []})
    result = run_cli("validate", "--workspace", str(workspace))
    assert result.returncode == 2
    assert "E_CONFIG" in result.stderr
    diagnostics = read_json(workspace / "diagnostics.json")
    assert diagnostics["code"] == "E_CONFIG"
    assert {item["field"] for item in diagnostics["diagnostics"]} == {
        "slots",
        "tick_minutes",
    }


def test_cli_writes_e_event_with_event_id(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    write_json(workspace / "wheel_spec.json", base_spec())
    write_json(
        workspace / "event_stream.json",
        {
            "events": [
                {
                    "event_id": "EVT-MISSING",
                    "event_type": "CANCEL",
                    "logical_minute": 5,
                    "station_id": "S01",
                    "sensor_id": "WL-01",
                    "target_alarm_id": "ALM-404",
                }
            ]
        },
    )
    result = run_cli("validate", "--workspace", str(workspace))
    assert result.returncode == 2
    assert "E_EVENT" in result.stderr
    diagnostics = read_json(workspace / "diagnostics.json")
    assert diagnostics["diagnostics"][0]["event_id"] == "EVT-MISSING"
    assert diagnostics["diagnostics"][0]["field"] == "target_alarm_id"

