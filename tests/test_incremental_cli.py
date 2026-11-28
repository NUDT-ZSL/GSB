from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from pet_interaction.cli import main
from pet_interaction.generator import generate_project
from pet_interaction.incremental import compare_results, run_incremental
from pet_interaction.loader import load_data


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "interaction_seed_20261129.json"
INVALID_PROP = ROOT / "samples" / "invalid_unknown_prop.json"
INVALID_KEYPOINT = ROOT / "samples" / "invalid_missing_keypoint.json"


def _base():
    return load_data(generate_project())


@pytest.mark.parametrize(
    ("patch", "expected_reused"),
    [
        (
            {"keypoint_updates": [{"actor": "pet", "frame": 70, "joint": "nose", "v": 300.0}]},
            ["turn_0001"],
        ),
        (
            {"event_updates": [{"id": "gesture_treat_r2", "start_frame": 70}]},
            ["turn_0001"],
        ),
        (
            {
                "operations": [
                    {"op": "replace", "path": "/events/2/start_frame", "value": 70}
                ]
            },
            ["turn_0001"],
        ),
        (
            {
                "prop_updates": [
                    {"id": "ball_blue", "min": [-1.0, -1.0, 4.8], "max": [0.0, 2.0, 5.5]}
                ]
            },
            [],
        ),
    ],
)
def test_incremental_matches_full_recompute(patch, expected_reused) -> None:
    result = run_incremental(_base(), patch)
    assert result["incremental"]["consistent"] is True
    assert result["incremental"]["first_mismatch"] is None
    assert result["incremental"]["reused_turn_ids"] == expected_reused


def test_incremental_only_recomputes_dependent_suffix() -> None:
    result = run_incremental(
        _base(),
        {"event_updates": [{"id": "gesture_treat_r2", "start_frame": 70}]},
    )
    metadata = result["incremental"]
    assert metadata["reused_turn_ids"] == ["turn_0001"]
    assert metadata["recomputed_turn_ids"] == ["turn_0002", "turn_0003"]
    assert metadata["recomputed_frame_range"]["start"] < 70
    assert result["turns"][1]["initiation_frame"] == 70


def test_incremental_keeps_prefix_turn_ids_when_new_event_precedes_round2() -> None:
    result = run_incremental(
        _base(),
        {
            "add_events": [
                {
                    "id": "new_snack",
                    "kind": "snack_present",
                    "prop_id": "treat_pouch",
                    "start_frame": 45,
                    "end_frame": 64,
                    "intensity": 0.5,
                }
            ]
        },
    )
    assert result["incremental"]["consistent"] is True
    assert result["incremental"]["reused_turn_ids"] == ["turn_0001"]
    assert [turn["initiation_frame"] for turn in result["turns"]] == [15, 65, 110]


def test_comparison_reports_first_turn_frame_field() -> None:
    base = _base()
    from pet_interaction.analysis import analyze_loaded

    full = analyze_loaded(base)
    altered = copy.deepcopy(full)
    altered["turns"][1]["status_trajectory"][2]["state"] = "tampered"
    comparison = compare_results(altered, full)
    assert comparison["consistent"] is False
    mismatch = comparison["first_mismatch"]
    assert mismatch["turn_id"] == "turn_0002"
    assert mismatch["frame"] == 67
    assert mismatch["field"] == "turns.status_trajectory.state"


def test_invalid_samples_return_error_codes(capsys) -> None:
    assert main(["validate", str(INVALID_PROP)]) == 2
    prop_error = json.loads(capsys.readouterr().err)
    assert prop_error["error"]["code"] == "E_PROP_UNKNOWN"
    assert prop_error["error"]["frame"] == 30
    assert prop_error["error"]["path"] == "events[1].prop_id"

    assert main(["validate", str(INVALID_KEYPOINT)]) == 2
    keypoint_error = json.loads(capsys.readouterr().err)
    assert keypoint_error["error"]["code"] == "E_KEYPOINT_MISSING"
    assert keypoint_error["error"]["frame"] == 40
    assert keypoint_error["error"]["path"] == "skeletons.pet.frames[40].keypoints.nose"


def test_diagnose_cli_does_not_modify_project_file(capsys) -> None:
    before = hashlib.sha256(SAMPLE.read_bytes()).hexdigest()
    assert main(["diagnose", str(SAMPLE), "--turn", "turn_0001"]) == 0
    output = capsys.readouterr().out
    after = hashlib.sha256(SAMPLE.read_bytes()).hexdigest()
    assert before == after
    assert "逐帧视线/手势轨迹" in output
    assert "turn_0001" in output


def test_incremental_cli_writes_result(tmp_path: Path) -> None:
    output = tmp_path / "incremental.json"
    patch = tmp_path / "patch.json"
    patch.write_text(
        json.dumps({"event_updates": [{"id": "gesture_treat_r2", "start_frame": 70}]}),
        encoding="utf-8",
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pet_interaction",
            "incremental",
            "--project",
            str(SAMPLE),
            "--patch",
            str(patch),
            "--out",
            str(output),
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    status = json.loads(completed.stdout)
    assert status["consistent"] is True
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["turns"][1]["initiation_frame"] == 70

