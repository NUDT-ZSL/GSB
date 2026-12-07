from __future__ import annotations

import numpy as np

from meteor_recon.acceptance import run_acceptance
from meteor_recon.camera import project_point
from meteor_recon.detector_tracker import detect_station, link_tracks
from meteor_recon.generator import (
    compare_tree_bytes,
    generate_sample,
    load_config,
)
from meteor_recon.jsonio import read_json
from meteor_recon.trajectory import fit_trajectory
from meteor_recon.triangulate import (
    compare_triangulation,
    independent_triangulate_point,
    triangulate_correspondence,
)


def _look_at_camera(center: list[float], target: np.ndarray) -> dict:
    delta = target - np.asarray(center, dtype=float)
    azimuth = float(np.rad2deg(np.arctan2(delta[0], delta[1])) % 360.0)
    altitude = float(
        np.rad2deg(np.arcsin(delta[2] / np.linalg.norm(delta)))
    )
    return {
        "station_position_enu_m": center,
        "center_enu_m": center,
        "yaw_deg": azimuth,
        "pitch_deg": altitude,
        "roll_deg": 0.0,
        "intrinsics": {
            "fx_px": 780.0,
            "fy_px": 780.0,
            "cx_px": 319.5,
            "cy_px": 239.5,
            "width_px": 640,
            "height_px": 480,
        },
    }


def test_fixed_seed_generation_is_byte_identical(tmp_path):
    config = load_config(seed=1234)
    first = generate_sample(config, tmp_path / "first")
    second = generate_sample(config, tmp_path / "second")
    comparison = compare_tree_bytes(first, second)
    assert comparison["identical"], comparison

    truth = read_json(first / "truth.json")
    station_b = next(
        station for station in truth["stations"] if station["station_id"] == "B"
    )
    assert station_b["timestamp_offset_ms"] == 37.0
    rendered = station_b["observations"][0]
    assert rendered["recorded_time_s"] == rendered["true_time_s"] + 0.037


def test_missing_injection_is_recovered_in_candidate(tmp_path):
    config = load_config()
    generate_sample(
        config,
        tmp_path / "sample",
        injection_missing={"B": [[12, 15], [27, 30]]},
    )
    frames = np.load(tmp_path / "sample" / "stations" / "B" / "frames.npy")
    camera_meta = read_json(tmp_path / "sample" / "stations" / "B" / "camera.json")
    _, detections = detect_station(
        frames,
        fps=100.0,
        timestamp_offset_ms=camera_meta["timestamp_offset_ms"],
    )
    candidates = link_tracks(detections, station_id="B")
    assert len(candidates) == 1
    assert candidates[0]["missing_frames"] == [12, 13, 14, 27, 28, 29]
    assert candidates[0]["start_time_s"] == 0.1 + 0.037
    assert candidates[0]["end_time_s"] == 0.4 + 0.037


def test_triangulation_and_rejection_rules():
    point = np.array([0.0, 0.0, 70000.0])
    camera_a = _look_at_camera([-18000.0, -12000.0, 1000.0], point)
    camera_b = _look_at_camera([18000.0, 12000.0, 1000.0], point)
    uv_a, _, _ = project_point(point, camera_a)
    uv_b, _, _ = project_point(point, camera_b)
    from meteor_recon.camera import pixel_to_ray

    direction_a, _ = pixel_to_ray(uv_a, camera_a)
    direction_b, _ = pixel_to_ray(uv_b, camera_b)
    result = triangulate_correspondence(
        point_id="test-point",
        time_s=0.2,
        uv_a=uv_a,
        uv_b=uv_b,
        direction_a=direction_a,
        direction_b=direction_b,
        camera_a=camera_a,
        camera_b=camera_b,
    )
    assert result["accepted"]
    assert np.linalg.norm(np.asarray(result["position_enu_m"]) - point) < 0.01

    independent = independent_triangulate_point(
        uv_a=uv_a, uv_b=uv_b, camera_a=camera_a, camera_b=camera_b
    )
    comparison = compare_triangulation(
        result["position_enu_m"], independent["point_enu_m"], tolerance_m=0.01
    )
    assert comparison["passed"]

    zero_parallax = triangulate_correspondence(
        point_id="zero-parallax",
        time_s=0.2,
        uv_a=uv_a,
        uv_b=uv_a,
        direction_a=direction_a,
        direction_b=direction_a,
        camera_a=camera_a,
        camera_b=camera_a,
    )
    assert not zero_parallax["accepted"]
    assert "parallax_too_small" in zero_parallax["rejection_reasons"]

    behind = triangulate_correspondence(
        point_id="behind",
        time_s=0.2,
        uv_a=uv_a,
        uv_b=uv_b,
        direction_a=-direction_a,
        direction_b=-direction_b,
        camera_a=camera_a,
        camera_b=camera_b,
    )
    assert not behind["accepted"]
    assert any("negative_depth" in reason for reason in behind["rejection_reasons"])


def test_trajectory_fit_marks_large_residual_untrusted():
    points = []
    for index in range(20):
        time_s = index / 100.0
        wobble = 150.0 * np.sin(index * 1.3)
        points.append(
            {
                "point_id": f"p-{index}",
                "time_s": time_s,
                "position_enu_m": [
                    100.0 * time_s,
                    200.0 * time_s + wobble,
                    90000.0 - 100000.0 * time_s,
                ],
                "accepted": True,
            }
        )
    fit = fit_trajectory(points, residual_rms_limit_m=20.0)
    assert fit["fitted"]
    assert not fit["trusted"]
    assert fit["trust_failure_reason"] == "trajectory_fit_residual_too_large"


def test_end_to_end_acceptance(tmp_path):
    report = run_acceptance(tmp_path / "acceptance", seed=20261208)
    assert report["passed"]
    assert report["checks"]["deterministic_rerun_identical"]
    assert report["checks"]["pair_truth_consistent"]
    assert report["checks"]["missing_frames_reconstructed"]
    assert report["checks"]["independent_recompute_passed"]
