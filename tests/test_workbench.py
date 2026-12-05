"""End-to-end acceptance tests for the deterministic workbench."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from dive_workbench.constants import CAMERAS, DEFAULT_SEED
from dive_workbench.generator import generate_samples
from dive_workbench.pipeline import (
    build_project,
    load_project,
    render_saved_segment,
)
from dive_workbench.revision import revise_camera
from dive_workbench.utils import read_json, read_ppm_timecode
from dive_workbench.webapp import create_app
import dive_workbench.webapp as webapp_module


@pytest.fixture(scope="session")
def generated_data(tmp_path_factory: pytest.TempPathFactory) -> Path:
    data_root = tmp_path_factory.mktemp("generated-data") / "data"
    generate_samples(DEFAULT_SEED, data_root)
    return data_root


@pytest.fixture(scope="session")
def base_project_path(
    tmp_path_factory: pytest.TempPathFactory, generated_data: Path
) -> Path:
    project_dir = tmp_path_factory.mktemp("base-project") / "seed_20240601"
    build_project(
        seed=DEFAULT_SEED,
        data_root=generated_data,
        project_dir=project_dir,
        render=True,
    )
    return project_dir / "project.json"


def test_embedded_timecode_and_truth(generated_data: Path) -> None:
    manifest = read_json(generated_data / "manifest.json")
    truth = read_json(generated_data / "truth.json")
    for camera_index, camera in enumerate(CAMERAS):
        descriptor = manifest["cameras"][camera]
        frame_path = (
            generated_data
            / descriptor["frames_dir"]
            / "frame_0000.ppm"
        )
        assert read_ppm_timecode(frame_path, camera_index) == 0
        assert truth["camera_models"][camera]["frame_count"] == descriptor["frame_count"]
    assert len(truth["clap_global_s"]) == 9
    assert len(truth["segments"]) == 5


def test_acceptance_truth_alignment_layout_and_render(
    tmp_path: Path, generated_data: Path, base_project_path: Path
) -> None:
    project = load_project(base_project_path)
    truth = read_json(generated_data / "truth.json")

    assert project["nonconforming"] == []
    for camera in CAMERAS:
        estimated = project["estimates"]["cameras"][camera]
        expected = truth["camera_models"][camera]
        assert abs(estimated["offset_s"] - expected["start_offset_s"]) <= 0.002
        assert abs(estimated["drift_ppm"] - expected["drift_ppm"]) <= 5.0

    pair_truth = {pair["pair_id"]: pair for pair in truth["pair_truth"]}
    for pair in project["estimates"]["pairs"]:
        expected = pair_truth[pair["pair_id"]]
        assert abs(pair["applied"]["drift_ppm"] - expected["drift_ppm"]) <= 5.0
        assert pair["main_peak_confidence"]["camera_a_min"] >= 0.15

    truth_segments = {segment["id"]: segment for segment in truth["segments"]}
    previous_end = None
    for segment in project["segments"]:
        expected = truth_segments[segment["id"]]
        assert (
            abs(segment["unified"]["start_s"] - expected["start_global_s"]) <= 0.002
        )
        assert abs(segment["unified"]["end_s"] - expected["end_global_s"]) <= 0.002
        if previous_end is not None:
            assert abs(segment["unified"]["start_s"] - previous_end) < 1e-9
        previous_end = segment["unified"]["end_s"]
        expected_sync_ms = (
            expected["gesture_global_s"] - expected["cue_global_s"]
        ) * 1e3
        assert abs(segment["sync"]["error_ms"] - expected_sync_ms) <= 50.0
        assert segment["layout"]["mask_metrics"]["overlap_pixels_max"] == 0
        assert segment["layout"]["mask_metrics"]["coverage_ratio_max"] == 0.0
        assert min(segment["layout"]["constraints"]["pip_main_inset_px"].values()) >= 12
        assert segment["assessment"]["passes"]

    for camera, audio in project["aligned_audio"].items():
        validation = audio["pulse_validation"]
        assert validation["matched_events"] == validation["total_events"]
        assert validation["max_abs_error_ms"] <= 2.0

    for segment in project["segments"]:
        output = tmp_path / "render-check" / segment["id"]
        manifest = render_saved_segment(
            base_project_path, segment["id"], output
        )
        assert [frame["sha256"] for frame in manifest["frames"]] == [
            frame["sha256"] for frame in segment["render"]["frames"]
        ]


def test_generator_repeated_run_is_byte_identical(generated_data: Path) -> None:
    before = read_json(generated_data / "checksums.json")["files"]
    generate_samples(DEFAULT_SEED, generated_data, overwrite=True)
    after = read_json(generated_data / "checksums.json")["files"]
    assert before == after


def test_incremental_revision_matches_full_recompute(
    tmp_path: Path, generated_data: Path, base_project_path: Path
) -> None:
    copied_project = tmp_path / "projects" / "seed_20240601"
    shutil.copytree(base_project_path.parent, copied_project)
    before = load_project(copied_project / "project.json")
    unaffected_before = next(
        segment for segment in before["segments"] if segment["id"] == "S01"
    )

    report = revise_camera(
        copied_project / "project.json",
        {
            "camera": "handheld",
            "offset_delta_ms": 8.0,
            "drift_ppm_delta": 12.0,
        },
        data_root=generated_data,
    )
    assert report["affected_pairs"] == [
        "poolside__handheld",
        "handheld__wide",
    ]
    assert report["affected_segments"] == ["S02", "S03", "S04", "S05"]
    assert report["reused_segments"] == ["S01"]
    assert report["consistency"]["consistent"]
    assert report["consistency"]["mismatch_count"] == 0

    after = load_project(copied_project / "project.json")
    unaffected_after = next(
        segment for segment in after["segments"] if segment["id"] == "S01"
    )
    assert unaffected_after == unaffected_before
    for segment in after["segments"]:
        assert segment["layout"]["mask_metrics"]["overlap_pixels_max"] == 0


def test_layout_api_and_project_local_rerender(
    tmp_path: Path,
    generated_data: Path,
    base_project_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_root = tmp_path / "projects"
    project_dir = project_root / "seed_20240601"
    shutil.copytree(base_project_path.parent, project_dir)
    monkeypatch.setattr(webapp_module, "PROJECTS_DIR", project_root)
    monkeypatch.setattr(webapp_module, "DATA_DIR", generated_data)
    client = create_app().test_client()

    response = client.get("/api/projects/seed_20240601")
    assert response.status_code == 200
    assert response.get_json()["seed"] == DEFAULT_SEED

    response = client.put(
        "/api/projects/seed_20240601/segments/S01/layout",
        json={"subtitle": {"x": 20, "y": 6, "width": 600, "height": 34}},
    )
    assert response.status_code == 200
    segment = response.get_json()["segment"]
    assert segment["layout"]["mask_metrics"]["overlap_pixels_max"] == 0
    assert segment["assessment"]["passes"]

    response = client.post(
        "/api/projects/seed_20240601/segments/S01/render",
        json={},
    )
    assert response.status_code == 200
    manifest = response.get_json()["manifest"]
    assert [frame["sha256"] for frame in manifest["frames"]] == [
        frame["sha256"] for frame in segment["render"]["frames"]
    ]
