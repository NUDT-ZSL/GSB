from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from drill_timeline.analyzer import analyze_project
from drill_timeline.generator import generate_project
from drill_timeline.verify import compare_snapshots, compare_with_truth


def test_generated_project_matches_truth(tmp_path: Path) -> None:
    project_dir = tmp_path / "project"
    generate_project(project_dir, seed=7)
    result = analyze_project(project_dir, tmp_path / "analysis")

    truth = json.loads((project_dir / "ground_truth.json").read_text(encoding="utf-8"))
    comparison = compare_with_truth(result, truth)
    assert comparison["passed"], comparison["differences"]
    assert result["composite"]["summary"]["full_coverage"] is True
    assert result["composite"]["summary"]["boundary_monotonic"] is True
    assert result["phase_timeline"]["ordering_consistent"] is True
    assert [phase["id"] for phase in result["phase_timeline"]["phases"]] == [
        "alarm",
        "evacuation",
        "stairwell",
        "assembly",
    ]
    assert all(
        report["low_confidence"] is False
        for report in result["clock_sync"]["cameras"]
    )
    assert result["completeness"]["summary"]["gap_count"] >= 8
    assert result["cue_alignment"]["summary"]["phase_count"] == 4


def test_incremental_recompute_matches_full_recompute(tmp_path: Path) -> None:
    project_dir = tmp_path / "project"
    generate_project(project_dir, seed=19)
    baseline = analyze_project(project_dir, tmp_path / "baseline")
    timestamp_fixes = {"cam_assembly_fixed": {"video_delta_s": 0.04}}
    script_adjustments = {
        "assembly": {"start_delta_s": 0.08, "end_delta_s": 0.08}
    }
    incremental = analyze_project(
        project_dir,
        tmp_path / "incremental",
        timestamp_fixes=timestamp_fixes,
        script_adjustments=script_adjustments,
        previous_result=baseline,
    )
    full = analyze_project(
        project_dir,
        tmp_path / "full",
        timestamp_fixes=timestamp_fixes,
        script_adjustments=script_adjustments,
        previous_result=baseline,
        full_recompute=True,
    )

    assert incremental["version"] == full["version"]
    assert incremental["version"] != baseline["version"]
    assert incremental["recompute"]["reused_composite_segments"]
    assert incremental["recompute"]["recomputed_composite_segments"]
    comparison = compare_snapshots(full, incremental)
    assert comparison["passed"], comparison["differing_sections"]


def test_bad_camera_is_reported_without_stopping_others(tmp_path: Path) -> None:
    project_dir = tmp_path / "project"
    generate_project(project_dir, seed=31)
    manifest = json.loads((project_dir / "project.json").read_text(encoding="utf-8"))
    bad_camera = next(
        camera for camera in manifest["cameras"] if camera["id"] == "cam_lobby_fixed"
    )
    timestamps_path = project_dir / bad_camera["timestamps_file"]
    timestamps = np.load(timestamps_path)
    timestamps[10], timestamps[11] = timestamps[11], timestamps[10]
    np.save(timestamps_path, timestamps)

    result = analyze_project(project_dir, tmp_path / "analysis_bad_timestamp")
    assert result["input_validation"]["valid_camera_count"] == 3
    assert any(
        item["code"] == "timestamp_not_monotonic"
        and item.get("camera_id") == "cam_lobby_fixed"
        for item in result["input_validation"]["errors"]
    )
    assert result["composite"]["segments"]


def test_missing_field_skips_only_that_camera(tmp_path: Path) -> None:
    project_dir = tmp_path / "project"
    generate_project(project_dir, seed=41)
    project_file = project_dir / "project.json"
    manifest = json.loads(project_file.read_text(encoding="utf-8"))
    del manifest["cameras"][1]["fps"]
    project_file.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    result = analyze_project(project_dir, tmp_path / "analysis_missing_field")
    assert result["input_validation"]["valid_camera_count"] == 3
    assert any(
        item["code"] == "missing_fields"
        and item.get("camera_id") == "cam_stair_fixed"
        for item in result["input_validation"]["errors"]
    )
    assert result["clock_sync"]["cameras"]

