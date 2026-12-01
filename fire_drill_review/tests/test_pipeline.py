from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np
import pytest

from fire_drill_eval.config import load_plan_config
from fire_drill_eval.errors import ConfigError
from fire_drill_eval.geometry import solve_azimuth_grid
from fire_drill_eval.matching import match_steps
from fire_drill_eval.synthesis import generate_sample
from fire_drill_eval.util import read_json, write_json


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_azimuth_geometry_recovers_known_direction():
    mics = [
        {"id": "M1", "x": -1.0, "y": 0.0},
        {"id": "M2", "x": 1.0, "y": 0.0},
        {"id": "M3", "x": 0.0, "y": -1.0},
        {"id": "M4", "x": 0.0, "y": 1.0},
    ]
    true_az = np.deg2rad(45.0)
    observations = []
    c = 343.0
    for i in range(4):
        for j in range(i + 1, 4):
            tau = ((mics[i]["x"] - mics[j]["x"]) * np.cos(true_az)
                   + (mics[i]["y"] - mics[j]["y"]) * np.sin(true_az)) / c
            observations.append((i, j, float(tau), 1.0))
    result = solve_azimuth_grid(observations, mics, c, grid_step_deg=0.01)
    assert abs((result["azimuth_deg"] - 45.0 + 180) % 360 - 180) < 0.1
    assert result["residual_rms_ms"] < 1e-6


def test_wav_writer_produces_standard_pcm(tmp_path):
    from fire_drill_eval.audio import write_wav, read_wav

    audio = np.array([[0.0, 0.25, -0.5, 0.9]], dtype=np.float64)
    path = tmp_path / "a.wav"
    write_wav(path, audio, 8000)
    with wave.open(str(path), "rb") as reader:
        assert reader.getnchannels() == 1
        assert reader.getsampwidth() == 2
        assert reader.getframerate() == 8000
    loaded, sr = read_wav(path)
    assert sr == 8000
    assert loaded.shape == (1, 4)
    assert np.allclose(loaded[0, 1], 0.25, atol=1 / 32767)


def test_synthesis_is_deterministic_and_writes_truth(tmp_path):
    config = {
        "sample_id": "unit-determinism",
        "seed": 42,
        "sample_rate": 8000,
        "duration_s": 3.0,
        "channels": 4,
        "sound_speed_mps": 343.0,
        "reference_mic_id": "M1",
        "mic_layout": [
            {"id": "M1", "x": 0.0, "y": 0.0, "z": 1.2, "heading_deg": 0},
            {"id": "M2", "x": 1.0, "y": 0.0, "z": 1.2, "heading_deg": 0},
            {"id": "M3", "x": 0.0, "y": 1.0, "z": 1.2, "heading_deg": 0},
            {"id": "M4", "x": -1.0, "y": 0.0, "z": 1.2, "heading_deg": 0},
        ],
        "events": [
            {"id": "ALARM", "type": "alarm", "start_s": 0.5, "end_s": 2.2,
             "azimuth_deg": 30.0, "range_m": 8.0, "snr_db": 14.0,
             "params": {"frequency_hz": 800.0, "beep_period_s": 0.6, "duty": 0.5}},
            {"id": "IMPACT", "type": "impact", "start_s": 2.3, "end_s": 2.8,
             "azimuth_deg": -60.0, "range_m": 7.0, "snr_db": 15.0,
             "params": {"strike_offsets_s": [0.0, 0.25]}},
        ],
    }
    first = generate_sample(config, tmp_path / "a")
    second = generate_sample(config, tmp_path / "b")
    assert (tmp_path / "a" / "recording.wav").read_bytes() == (tmp_path / "b" / "recording.wav").read_bytes()
    assert (tmp_path / "a" / "ground_truth.json").read_bytes() == (tmp_path / "b" / "ground_truth.json").read_bytes()
    truth = read_json(first["ground_truth"])
    assert len(truth["events"]) == 2
    assert truth["events"][0]["start_sample"] == int(round(0.5 * 8000))
    assert truth["events"][0]["azimuth_deg"] == 30.0


def test_plan_validation_reports_missing_tolerance(tmp_path):
    plan = read_json(PROJECT_ROOT / "configs" / "plan_night.json")
    del plan["steps"][1]["tolerance_s"]
    path = tmp_path / "bad_plan.json"
    write_json(path, plan)
    with pytest.raises(ConfigError) as excinfo:
        load_plan_config(path)
    assert "S2" in str(excinfo.value)
    assert "tolerance_s" in str(excinfo.value)


def test_default_config_files_are_valid():
    from fire_drill_eval.config import load_sample_config

    sample = load_sample_config(PROJECT_ROOT / "configs" / "default_drill.json")
    plan = load_plan_config(PROJECT_ROOT / "configs" / "plan_night.json")
    assert 4 <= sample["channels"] <= 8
    assert len(sample["mic_layout"]) == sample["channels"]
    assert [step["step_id"] for step in plan["steps"]] == ["S1", "S2", "S3", "S4"]
    assert all(step["tolerance_s"] >= 0 for step in plan["steps"])


def test_matching_accepts_exact_tolerance_boundaries():
    plan = load_plan_config(PROJECT_ROOT / "configs" / "plan_night.json")
    events = []
    for index, step in enumerate(plan["steps"], start=1):
        events.append({
            "event_id": f"EV-B{index:03d}",
            "event_type": step["required_type"],
            "start_s": step["window_end_s"],
            "end_s": step["window_end_s"] + 1.0,
            "detection_confidence": 0.9,
            "localization": {},
        })
    result = match_steps(events, plan)
    matched = {item["step_id"]: item["matched_event_id"] for item in result["step_results"]}
    assert matched == {
        "S1": "EV-B001",
        "S2": "EV-B002",
        "S3": "EV-B003",
        "S4": "EV-B004",
    }
    assert all(item["reason_code"] == "matched" for item in result["step_results"])


def test_same_event_cannot_be_assigned_to_two_steps(tmp_path):
    plan = {
        "plan_id": "unit-uniqueness",
        "array_origin_m": [0.0, 0.0],
        "steps": [
            {
                "step_id": "A1", "order": 1, "name": "第一警报点", "required_type": "alarm",
                "target_time_s": 5.0, "tolerance_s": 2.0,
                "work_point": {"point_id": "P1", "x_m": 1.0, "y_m": 0.0, "radius_m": 1.0,
                               "azimuth_tolerance_deg": 10.0},
            },
            {
                "step_id": "A2", "order": 2, "name": "第二警报点", "required_type": "alarm",
                "target_time_s": 6.0, "tolerance_s": 2.0,
                "work_point": {"point_id": "P2", "x_m": 2.0, "y_m": 0.0, "radius_m": 1.0,
                               "azimuth_tolerance_deg": 10.0},
            },
        ],
    }
    path = tmp_path / "same_type_plan.json"
    write_json(path, plan)
    normalized = load_plan_config(path)
    events = [{
        "event_id": "EV-ONLY", "event_type": "alarm", "start_s": 5.5, "end_s": 7.0,
        "detection_confidence": 0.9, "localization": {},
    }]
    result = match_steps(events, normalized)
    by_step = {item["step_id"]: item for item in result["step_results"]}
    assert by_step["A1"]["matched_event_id"] == "EV-ONLY"
    assert by_step["A2"]["matched_event_id"] is None
    assert by_step["A2"]["reason_code"] == "occupied_by_higher_priority"
    assert result["mappings"][0]["event_id"] == "EV-ONLY"
    assert len(result["mappings"]) == 1
