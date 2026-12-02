"""End-to-end deterministic acceptance workflow and hand-checks."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from .generator import apply_beat_revision, generate_sample_project
from .incremental import compare_pipeline_results, run_incremental, write_consistency_report
from .pipeline import load_truth_frames, run_pipeline, write_reports
from .schema import load_project_bundle, load_project
from .mapping import prepare_track


def _load_tracks(project_dir: str | Path):
    project, clips = load_project_bundle(project_dir)
    tracks = {camera_id: prepare_track(clip) for camera_id, clip in clips.items()}
    truth = load_truth_frames(project)
    return project, tracks, truth


def verify_hand_checks(result) -> dict[str, Any]:
    expected_path = result.project.root / "truth" / "hand_check_expected.json"
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    beats_by_id = {beat["beat_id"]: beat for beat in result.beat_results}
    checks: list[dict[str, Any]] = []

    for item in expected["beats"]:
        beat = beats_by_id[item["beat_id"]]
        record = beat["canonical_target_record"]
        actual = {
            "target_frame": beat["target_frame"],
            "source_position": record["source_position"],
            "left_source_frame": record["left_source_frame"],
            "right_source_frame": record["right_source_frame"],
            "weight": record["interpolation_weight"],
            "method": record["method"],
        }
        expected_actual = {
            "target_frame": item["expected_target_frame"],
            "left_source_frame": item["expected_left_source_frame"],
            "right_source_frame": item["expected_right_source_frame"],
            "weight": item["expected_weight"],
            "method": item["expected_method"],
        }
        if "expected_source_position" in item:
            expected_actual["source_position"] = item["expected_source_position"]
        if "expected_source_position_at_target_frame" in item:
            expected_actual["source_position"] = item["expected_source_position_at_target_frame"]

        mismatches = []
        for key, expected_value in expected_actual.items():
            actual_value = actual[key]
            if isinstance(expected_value, float):
                ok = abs(float(actual_value) - float(expected_value)) < 1e-9
            else:
                ok = actual_value == expected_value
            if not ok:
                mismatches.append({"field": key, "expected": expected_value, "actual": actual_value})
        checks.append(
            {
                "beat_id": item["beat_id"],
                "passed": not mismatches,
                "mismatches": mismatches,
                "actual": actual,
            }
        )

    shot_checks = []
    table_by_shot = {row["shot_id"]: row for row in result.shot_table}
    for item in expected["shot_ranges"]:
        row = table_by_shot[item["shot_id"]]
        ok = row["start_frame"] == item["start_frame"] and row["end_frame_exclusive"] == item["end_frame_exclusive"]
        shot_checks.append({"shot_id": item["shot_id"], "passed": ok, "actual": {
            "start_frame": row["start_frame"],
            "end_frame_exclusive": row["end_frame_exclusive"],
        }})

    passed = all(check["passed"] for check in checks) and all(check["passed"] for check in shot_checks)
    return {"passed": passed, "beat_checks": checks, "shot_range_checks": shot_checks}


def run_schema_guard_check() -> dict[str, Any]:
    """Exercise E_SCHEMA collection while valid cameras continue loading."""

    with tempfile.TemporaryDirectory(prefix="puppet_schema_") as temp_name:
        root = Path(temp_name)
        camera_dir = root / "cameras"
        camera_dir.mkdir()
        frames = np.zeros((3, 8, 8, 3), dtype=np.uint8)
        np.save(camera_dir / "good_frames.npy", frames)
        np.save(camera_dir / "good_times.npy", np.array([0.0, 1 / 25, 2 / 25], dtype=np.float64))
        np.save(camera_dir / "bad_times.npy", np.array([0.0, 0.0, 0.1], dtype=np.float64))
        manifest = {
            "project_id": "schema_guard",
            "seed": 1,
            "target_fps": 25,
            "program_duration_s": 2.0,
            "policies": {},
            "cameras": [
                {
                    "camera_id": "C_GOOD",
                    "name": "good",
                    "role": "test",
                    "fps": 25,
                    "start_timestamp_s": 0.0,
                    "width": 8,
                    "height": 8,
                    "frames_file": "cameras/good_frames.npy",
                    "timestamps_file": "cameras/good_times.npy",
                },
                {
                    "camera_id": "C_BAD_FPS",
                    "name": "bad fps",
                    "role": "test",
                    "fps": 0,
                    "start_timestamp_s": 0.0,
                    "width": 8,
                    "height": 8,
                    "frames_file": "cameras/good_frames.npy",
                    "timestamps_file": "cameras/good_times.npy",
                },
                {
                    "camera_id": "C_BAD_TIME",
                    "name": "bad timestamps",
                    "role": "test",
                    "fps": 25,
                    "start_timestamp_s": 0.0,
                    "width": 8,
                    "height": 8,
                    "frames_file": "cameras/good_frames.npy",
                    "timestamps_file": "cameras/bad_times.npy",
                },
            ],
            "shots": [
                {"shot_id": "S1", "title": "x", "start_time_s": 0.0, "end_time_s": 2.0, "master_camera_id": "C_GOOD"}
            ],
            "beats": [
                {"beat_id": "B1", "seq": 1, "beat_type": "action", "shot_id": "S1", "time_s": 0.5},
                {"beat_id": "B2", "seq": 1, "beat_type": "dialogue", "shot_id": "S1", "time_s": 9.0},
            ],
            "camera_bindings": [{"shot_id": "S1", "camera_id": "C_GOOD", "role": "master"}],
        }
        (root / "project.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        project, clips = load_project_bundle(root)
        issue_dicts = [issue.to_dict() for issue in project.issues]
        paths = {(issue.entity, issue.field_path) for issue in project.issues}
        fps_issue = any(issue["code"] == "E_SCHEMA" and issue["entity"] == "camera:C_BAD_FPS" and "fps" in issue["field_path"] for issue in issue_dicts)
        time_issue = any(issue["code"] == "E_SCHEMA" and issue["entity"] == "camera:C_BAD_TIME" and "timestamps" in issue["field_path"] for issue in issue_dicts)
        seq_issue = any("duplicate beat sequence" in issue["message"] for issue in issue_dicts)
        range_issue = any(issue["entity"] == "beat:B2" and "time_s" in issue["field_path"] for issue in issue_dicts)
        good_loaded = "C_GOOD" in clips
        passed = bool(fps_issue and time_issue and seq_issue and range_issue and good_loaded)
        return {
            "passed": passed,
            "issues": issue_dicts,
            "loaded_cameras": sorted(clips.keys()),
            "checks": {
                "camera_fps_schema_issue": fps_issue,
                "timestamp_monotonic_schema_issue": time_issue,
                "duplicate_beat_seq_schema_issue": seq_issue,
                "beat_out_of_range_schema_issue": range_issue,
                "valid_camera_continues_loading": good_loaded,
            },
        }


def run_acceptance(workdir: str | Path = "runtime") -> dict[str, Any]:
    work = Path(workdir)
    generated_project = work / "project"
    original_report = work / "reports" / "original"
    revised_project = work / "project_revised"
    incremental_report = work / "reports" / "revised_incremental"
    full_report = work / "reports" / "revised_full"
    consistency_path = work / "reports" / "incremental_consistency.json"
    hand_check_path = work / "reports" / "hand_checks.json"
    schema_check_path = work / "reports" / "schema_guard.json"
    summary_path = work / "reports" / "acceptance_summary.json"

    for directory in (original_report, incremental_report, full_report):
        if directory.exists():
            shutil.rmtree(directory)
    consistency_path.unlink(missing_ok=True)
    hand_check_path.unlink(missing_ok=True)
    schema_check_path.unlink(missing_ok=True)
    summary_path.unlink(missing_ok=True)

    generate_sample_project(generated_project)
    original_project, original_tracks, original_truth = _load_tracks(generated_project)
    original_result = run_pipeline(original_project, original_tracks, original_truth)
    write_reports(original_result, original_report)
    hand_checks = verify_hand_checks(original_result)
    hand_check_path.parent.mkdir(parents=True, exist_ok=True)
    hand_check_path.write_text(json.dumps(hand_checks, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    schema_guard = run_schema_guard_check()
    schema_check_path.write_text(json.dumps(schema_guard, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    revised_project_path = apply_beat_revision(generated_project, beat_id="B06", new_time_s=5.42)
    revised_project, revised_tracks, revised_truth = _load_tracks(revised_project_path)
    revision = json.loads((revised_project_path / "revision.json").read_text(encoding="utf-8"))

    incremental_result, incremental_meta = run_incremental(
        revised_project,
        revised_tracks,
        revised_truth,
        original_report,
        revision,
    )
    write_reports(incremental_result, incremental_report)

    full_result = run_pipeline(revised_project, revised_tracks, revised_truth)
    write_reports(full_result, full_report)

    consistency = compare_pipeline_results(full_result, incremental_result, incremental_meta)
    write_consistency_report(consistency_path, consistency)

    over_threshold = [
        {
            "shot_id": item["shot_id"],
            "master_camera_id": item["master_camera_id"],
            "interpolation_ratio": item["interpolation_ratio"],
            "max_beat_deviation_s": item["max_beat_deviation_s"],
            "reasons": item["threshold_reasons"],
            "recommendation": item["recommendation"],
            "quality_failure_ids": item["quality_failure_ids"],
        }
        for item in original_result.shot_summaries
        if item["over_threshold"]
    ]
    quality_failures = [
        {
            "inserted_id": row["inserted_id"],
            "shot_id": row["shot_id"],
            "camera_id": row["camera_id"],
            "psnr_db": row["psnr_db"],
            "ssim": row["ssim"],
            "occlusion_pixel_ratio": row["occlusion_pixel_ratio"],
            "me_failure_ratio": row["me_failure_ratio"],
            "primary_cause": row["primary_cause"],
        }
        for row in original_result.quality_rows
        if row["below_quality_limit"]
    ]

    summary = {
        "passed": bool(hand_checks["passed"] and schema_guard["passed"] and consistency["conclusion"] == "CONSISTENT"),
        "paths": {
            "project": str(generated_project),
            "revised_project": str(revised_project_path),
            "original_report": str(original_report),
            "incremental_report": str(incremental_report),
            "full_report": str(full_report),
            "hand_checks": str(hand_check_path),
            "schema_guard": str(schema_check_path),
            "incremental_consistency": str(consistency_path),
        },
        "hand_checks_passed": hand_checks["passed"],
        "schema_guard_passed": schema_guard["passed"],
        "incremental_conclusion": consistency["conclusion"],
        "incremental_scope": {
            "affected_shot_ids": consistency["affected_shot_ids"],
            "recomputed_track_keys": consistency["recomputed_track_keys"],
            "reused_baseline_track_keys": consistency["reused_baseline_track_keys"],
        },
        "counts": {
            "shots": len(original_result.shot_table),
            "camera_tracks": len(original_result.track_results),
            "inserted_frames": len(original_result.assets),
            "quality_rows": len(original_result.quality_rows),
            "over_threshold_shots": len(over_threshold),
            "quality_failures": len(quality_failures),
        },
        "over_threshold_shots": over_threshold,
        "quality_failures": quality_failures,
        "accounting": original_result.accounting,
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return summary
