"""End-to-end smoke tests for the offline plankton kernel."""

import json
import os
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from plankton.cli import load_config
from plankton.generator import generate_sequence
from plankton.pipeline import run_pipeline
from plankton.validation import validate_against_ground_truth


CONFIG_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "configs", "pipeline_config.json")
)


def _run_scenario(scenario: str, workdir: str) -> tuple[dict, dict]:
    cfg = load_config(CONFIG_PATH)
    seq_dir = os.path.join(workdir, f"seq_{scenario}")
    generate_sequence(seq_dir, scenario, 20261204, cfg, num_frames=5)
    report = run_pipeline(
        seq_dir, cfg, os.path.join(workdir, f"report_{scenario}.json")
    )
    validation = validate_against_ground_truth(seq_dir, report)
    return report, validation


def test_nominal_reconstruction():
    with tempfile.TemporaryDirectory() as workdir:
        report, validation = _run_scenario("nominal", workdir)
        assert report["num_frames"] == 5
        assert validation["count_truth"] == 7
        assert validation["count_reconstructed"] >= 5
        assert validation["position_error_mm"]["median"] is not None
        assert validation["position_error_mm"]["median"] < 0.3
        assert validation["body_length_relative_error"]["median"] < 0.4
        counts = report["triangulation_cross_check"]["attribution_counts"]
        assert "agreement" in counts


def test_weak_texture_degradation_branch():
    with tempfile.TemporaryDirectory() as workdir:
        report, validation = _run_scenario("weak_texture", workdir)
        categories = report["degradation"]["category_counts"]
        assert categories.get("weak_texture", 0) > 0
        checks = validation["scenario_degradation_checks"]
        assert checks["weak_texture_flag_present"]
        assert report["degradation"]["excluded_from_individual_statistics"] is True


def test_overlap_separation():
    with tempfile.TemporaryDirectory() as workdir:
        report, validation = _run_scenario("overlap", workdir)
        # Dense overlap pairs are separable where the point cloud resolves two
        # bodies; the kernel must never inflate the count with false detections.
        assert report["individual_count"] <= validation["count_truth"]
        assert validation["false_detections"] == 0
        assert all(ev["basis"] for ev in report["overlap_events"])
        assert validation["count_missed"] <= validation["count_truth"]


def test_scale_sources_and_conflict_flag():
    with tempfile.TemporaryDirectory() as workdir:
        report, _ = _run_scenario("nominal", workdir)
        scale = report["scale"]
        assert scale["stage_scale"] is not None
        assert scale["marker_scale"] is not None
        assert isinstance(scale["conflict"], bool)
        assert any(obs["source"] == "stage" for obs in scale["observations"])


def test_point_records_are_complete():
    with tempfile.TemporaryDirectory() as workdir:
        report, _ = _run_scenario("nominal", workdir)
        for point in report["point_cloud"]:
            assert "parallax_deg" in point
            assert "participating_frames" in point
            assert "reprojection_error_px" in point
            if not point["accepted"]:
                assert point["reject_reasons"]
                # Rejected points remain in the report but must carry an
                # explicit reject reason and stay out of individual statistics.
                assert point["track_id"] >= 0
                clustered = {
                    tid for ind in report["individuals"]
                    for tid in ind["point_track_ids"]
                }
                assert point["track_id"] not in clustered


if __name__ == "__main__":
    failures = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            try:
                func()
                print(f"PASS {name}")
            except AssertionError as exc:
                failures += 1
                print(f"FAIL {name}: {exc}")
    raise SystemExit(1 if failures else 0)
