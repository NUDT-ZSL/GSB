from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from art_refocus.audit import (
    audit_pipeline_result,
    run_incremental_change_verification,
    run_resume_verification,
)
from art_refocus.config import load_camera, load_focus_config
from art_refocus.pipeline import (
    compare_with_full_recompute,
    execute_pipeline,
)
from art_refocus.synth import generate_sequence
from art_refocus.validation import validate_sequence


@pytest.fixture(scope="module")
def workspace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("art_refocus_acceptance")
    generate_sequence(
        root / "inputs",
        seed=20261206,
        frame_count=10,
        width=192,
        height=144,
    )
    return root


@pytest.fixture(scope="module")
def pipeline_run(workspace: Path):
    inputs = workspace / "inputs"
    result = execute_pipeline(
        inputs / "sequence",
        inputs / "camera.json",
        inputs / "focus_candidates.json",
        workspace / "run",
        seed=20261206,
        use_cache=True,
        write_outputs=True,
    )
    focus = load_focus_config(inputs / "focus_candidates.json")
    comparison = compare_with_full_recompute(result, focus)
    return result, focus, comparison


def test_generation_is_bitwise_reproducible(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    generate_sequence(first, seed=314159, frame_count=4, width=128, height=96)
    generate_sequence(second, seed=314159, frame_count=4, width=128, height=96)
    first_files = sorted((first / "sequence").glob("*.npz"))
    second_files = sorted((second / "sequence").glob("*.npz"))
    assert [path.name for path in first_files] == [path.name for path in second_files]
    for left_path, right_path in zip(first_files, second_files):
        with np.load(left_path, allow_pickle=False) as left, np.load(
            right_path, allow_pickle=False
        ) as right:
            assert set(left.files) == set(right.files)
            for key in left.files:
                assert np.array_equal(left[key], right[key]), (left_path.name, key)


def test_validation_rejects_bad_entries_without_stopping_batch(
    workspace: Path, tmp_path: Path
) -> None:
    sequence_copy = tmp_path / "sequence"
    shutil.copytree(workspace / "inputs" / "sequence", sequence_copy)
    manifest = json.loads((sequence_copy / "manifest.json").read_text(encoding="utf-8"))
    first_file = manifest["frames"][0]["file"]
    manifest["frames"].append(
        {"frame_id": int(manifest["frames"][0]["frame_id"]), "file": first_file}
    )
    manifest["frames"].append({"frame_id": 777, "file": "missing.npz"})
    with np.load(sequence_copy / first_file, allow_pickle=False) as data:
        arrays = {name: np.asarray(data[name]) for name in data.files}
    arrays["frame_id"] = np.asarray(555, dtype=np.int32)
    arrays["image"] = arrays["image"][:-20, :-20]
    arrays["depth_masks"] = arrays["depth_masks"][:-20, :-20]
    np.savez_compressed(sequence_copy / "bad_size.npz", **arrays)
    manifest["frames"].append({"frame_id": 555, "file": "bad_size.npz"})
    (sequence_copy / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    camera = load_camera(workspace / "inputs" / "camera.json")
    focus = load_focus_config(workspace / "inputs" / "focus_candidates.json")
    validation = validate_sequence(sequence_copy, camera, focus)
    assert len(validation.accepted) == 10
    assert len(validation.issues) == 3
    assert {issue.code for issue in validation.issues} >= {
        "frame_id_conflict",
        "missing_file",
        "size_or_shape",
    }


def test_focus_depth_adjustment_is_accepted_with_warning(
    workspace: Path, tmp_path: Path
) -> None:
    sequence_copy = tmp_path / "sequence"
    shutil.copytree(workspace / "inputs" / "sequence", sequence_copy)
    focus_config = json.loads(
        (workspace / "inputs" / "focus_candidates.json").read_text(encoding="utf-8")
    )
    focus_config["candidates"][1]["depth"] += 0.04
    focus_path = tmp_path / "focus_candidates.json"
    focus_path.write_text(
        json.dumps(focus_config, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    camera = load_camera(workspace / "inputs" / "camera.json")
    focus = load_focus_config(focus_path)
    validation = validate_sequence(sequence_copy, camera, focus)
    assert len(validation.accepted) == 10
    assert len(validation.issues) == 0
    assert len(validation.warnings) == 10
    assert all(
        warning.code == "focus_config_overrides_embedded_candidates"
        for warning in validation.warnings
    )


def test_radius_estimation_calibration_and_refocus(pipeline_run) -> None:
    result, focus, comparison = pipeline_run
    truth = np.stack([estimate.truth for estimate in result.estimates])
    estimates = np.stack([estimate.radii for estimate in result.estimates])
    absolute_bias = np.abs(estimates - truth)
    assert float(np.median(absolute_bias)) <= 0.75
    assert float(np.mean(absolute_bias)) <= 1.0
    reliable = np.stack([estimate.reliable for estimate in result.estimates])
    assert float(reliable.mean()) >= 0.75
    for model in result.calibration.models.values():
        assert model.monotonicity["strict"] is True
        assert model.invalid_intervals

    gains = []
    controlled = []
    for record in result.refocus_results.values():
        target_radius = float(record.metrics["input_sigma"][record.target_layer])
        if target_radius > 0.5:
            gains.append(record.metrics["target_sharpness_gain_ratio"])
        bg_ratio = record.metrics["background_high_frequency_ratio"]
        if np.isfinite(bg_ratio):
            controlled.append(bg_ratio <= 1.12)
    assert float(np.mean(np.asarray(gains) > 1.0)) >= 0.85
    assert float(np.mean(controlled)) >= 0.90
    assert comparison["exact_pixel_equal"] is True
    assert result.scan.data["summary"]["outlier_frames"] == []

    estimate_map = np.load(result.output_dir / "radius_estimates.npz")
    assert estimate_map["radii"].shape == (len(result.estimates), len(focus.layer_depths))
    assert estimate_map["radius_truth"].shape == estimate_map["radii"].shape
    assert (result.output_dir / "radius_bias_report.json").exists()
    assert (result.output_dir / "valid_masks.npz").exists()
    assert (result.output_dir / "frame_index.json").exists()
    assert (result.output_dir / "frame_diagnostics.txt").exists()
    assert "target_clarity" in (result.output_dir / "frame_diagnostics.txt").read_text(
        encoding="utf-8"
    )
    for candidate in focus.candidates:
        safe = candidate.id.replace("/", "_")
        focus_dir = result.output_dir / "refocus" / safe
        assert (focus_dir / "sequence.npz").exists()
        assert (focus_dir / "index.json").exists()
        assert len(list(focus_dir.glob("transition_*.png"))) == len(
            result.validation.accepted
        )


def test_injected_blur_mismatch_frames_are_detected(tmp_path: Path) -> None:
    inputs = tmp_path / "inputs"
    generate_sequence(
        inputs,
        seed=20261206,
        frame_count=12,
        width=192,
        height=144,
        inject_mismatch="3,7",
    )
    result = execute_pipeline(
        inputs / "sequence",
        inputs / "camera.json",
        inputs / "focus_candidates.json",
        tmp_path / "run",
        seed=20261206,
        use_cache=True,
        write_outputs=True,
    )
    assert set(result.scan.data["summary"]["outlier_frames"]) == {3, 7}
    manifest = json.loads(
        (inputs / "sequence" / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["injected_mismatch_frames"] == [3, 7]


def test_resume_and_local_incremental_checks(workspace: Path, pipeline_run) -> None:
    result, focus, _comparison = pipeline_run
    resume = run_resume_verification(
        workspace / "inputs" / "sequence",
        workspace / "inputs" / "camera.json",
        workspace / "inputs" / "focus_candidates.json",
        workspace / "run",
        seed=20261206,
    )
    assert resume["passed"] is True
    assert resume["resumed_cache_stats"]["estimate_misses"] == 1
    assert resume["resumed_cache_stats"]["synthesis_misses"] == 1
    assert resume["full_recompute_comparison"]["exact_pixel_equal"] is True

    incremental = run_incremental_change_verification(
        workspace / "inputs" / "sequence",
        workspace / "inputs" / "camera.json",
        workspace / "inputs" / "focus_candidates.json",
        workspace / "run",
        seed=20261206,
    )
    assert incremental["passed"] is True
    assert incremental["dependency_scope_matches"] is True
    assert incremental["full_recompute_comparison"]["exact_pixel_equal"] is True
    assert incremental["cache_stats_after_change"]["estimate_misses"] == 1


def test_audit_report_contains_all_acceptance_sections(pipeline_run) -> None:
    result, focus, comparison = pipeline_run
    report = audit_pipeline_result(
        result,
        focus,
        sequence_dir=result.validation.sequence_dir,
        camera_path=result.validation.sequence_dir.parent / "camera.json",
        focus_path=result.validation.sequence_dir.parent / "focus_candidates.json",
        seed=20261206,
        deep_checks=False,
        existing_full_comparison=comparison,
    )
    assert report["status"] == "pass"
    assert report["focus_recommendation"]["recommended_focus_id"] is not None
    text = (result.output_dir / "audit_report.txt").read_text(encoding="utf-8")
    assert "full recompute pixel check" in text
    assert "recommended_focus=" in text

