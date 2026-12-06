from __future__ import annotations

from pathlib import Path

import numpy as np

from nightfusion.config import ProcessingConfig
from nightfusion.generator import append_frame, generate_dataset
from nightfusion.pipeline import compare_incremental_with_full, compute_run, write_run
from nightfusion.registration import overlap_residuals


def test_registration_weights_and_ghost_detection(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset"
    generate_dataset(
        dataset, seed=1042, frame_count=4, width=640, height=480, block_size=80
    )
    config = ProcessingConfig()
    result = compute_run(dataset, config)

    non_reference = [
        frame.record
        for frame in result.frames
        if frame.frame_id != result.manifest["reference_frame"]
    ]
    assert all(frame["inlier_count"] > 0 for frame in non_reference)
    assert all(frame["homography"] is not None for frame in non_reference)
    mean_error = float(
        np.mean([frame["truth_homography_error"]["mean_corner_px"] for frame in non_reference])
    )
    max_error = float(
        np.max([frame["truth_homography_error"]["max_corner_px"] for frame in non_reference])
    )
    assert mean_error < 3.0
    assert max_error < 6.0

    populated = result.weights.sum(axis=0) > 0
    assert float(np.max(np.abs(result.weights.sum(axis=0)[populated] - 1.0))) < 2e-6
    assert result.fusion["ghost_alerts"]
    assert all(
        frame.record["weight_share"] >= 0.0
        and frame.record["effective_pixels"] >= 0
        for frame in result.frames
    )


def test_incremental_matches_full_recompute(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset"
    generate_dataset(
        dataset, seed=1042, frame_count=3, width=320, height=240, block_size=80
    )
    config = ProcessingConfig()
    previous = compute_run(dataset, config)
    previous_dir = tmp_path / "previous"
    write_run(previous, previous_dir)

    append_frame(dataset)
    incremental = compute_run(dataset, config, previous_dir=previous_dir)
    assert incremental.incremental is not None
    assert incremental.incremental["new_frame_ids"] == ["frame_003"]
    assert incremental.incremental["reused_frame_ids"] == [
        "frame_000",
        "frame_001",
        "frame_002",
    ]
    comparison = compare_incremental_with_full(incremental, config)
    assert comparison["diff_pixels"] == 0
    assert comparison["max_abs_difference"] <= config.full_compare_tolerance
    assert comparison["levels_match"]


def test_residual_threshold_flags_suspicious_overlap() -> None:
    config = ProcessingConfig()
    height, width = 160, 160
    reference = np.tile(np.linspace(0.0, 1.0, width, dtype=np.float32), (height, 1))
    aligned = 1.0 - reference
    valid = np.ones((height, width), dtype=bool)
    result = overlap_residuals(aligned, reference, valid, config)
    assert result["suspicious"]
    assert result["mean_abs"] > config.residual_mean_threshold
    assert result["suspicious_bbox"] == {
        "x": 0,
        "y": 0,
        "width": width,
        "height": height,
    }
