from __future__ import annotations

import copy

import pytest

from pet_interaction.errors import BusinessError
from pet_interaction.generator import generate_project
from pet_interaction.loader import load_data


def test_generator_is_reproducible() -> None:
    first = generate_project(seed=20261129)
    second = generate_project(seed=20261129)
    third = generate_project(seed=7)
    assert first == second
    assert first != third
    assert first["generation"]["seed"] == 20261129
    assert len(first["video"]["timecodes_ms"]) == first["video"]["frame_count"]


def test_unknown_prop_error_has_frame_and_path() -> None:
    project = generate_project(anomalies=["unknown-prop"])
    with pytest.raises(BusinessError) as caught:
        load_data(project)
    error = caught.value
    assert error.code == "E_PROP_UNKNOWN"
    assert error.frame == 30
    assert error.path == "events[1].prop_id"


def test_missing_keypoint_error_has_frame_and_path() -> None:
    project = generate_project(anomalies=["missing-keypoint"])
    with pytest.raises(BusinessError) as caught:
        load_data(project)
    error = caught.value
    assert error.code == "E_KEYPOINT_MISSING"
    assert error.frame == 40
    assert error.path == "skeletons.pet.frames[40].keypoints.nose"


def test_timecode_must_align_with_keypoint_frame() -> None:
    project = generate_project()
    project["skeletons"]["pet"]["frames"][10]["timecode_ms"] += 1.0
    with pytest.raises(BusinessError) as caught:
        load_data(project)
    assert caught.value.code == "E_TIMECODE_MISMATCH"
    assert caught.value.frame == 10
    assert caught.value.path == "skeletons.pet.frames[10].timecode_ms"


def test_keypoint_joint_set_must_match_declared_names() -> None:
    project = generate_project()
    project["skeletons"]["owner"]["frames"][5]["keypoints"]["mystery_joint"] = {
        "u": 1.0,
        "v": 1.0,
        "depth": 2.0,
    }
    with pytest.raises(BusinessError) as caught:
        load_data(project)
    assert caught.value.code == "E_KEYPOINT_EXTRA"
    assert caught.value.frame == 5
    assert caught.value.path == "skeletons.owner.frames[5].keypoints.mystery_joint"


def test_missing_video_timecode_is_rejected() -> None:
    project = generate_project()
    project["video"]["timecodes_ms"][20] += 0.5
    with pytest.raises(BusinessError) as caught:
        load_data(project)
    assert caught.value.code == "E_VIDEO_TIMECODE"
    assert caught.value.frame == 20
    assert caught.value.path == "video.timecodes_ms[20]"


def test_structural_schema_failure_uses_schema_code() -> None:
    project = generate_project()
    project = copy.deepcopy(project)
    del project["video"]
    with pytest.raises(BusinessError) as caught:
        load_data(project)
    assert caught.value.code == "E_SCHEMA"
    assert caught.value.path == "$"

