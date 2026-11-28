from __future__ import annotations

import copy

import pytest

from seismic_exhibit.errors import BusinessError
from seismic_exhibit.models import parse_project


def _error_code(payload: dict) -> BusinessError:
    with pytest.raises(BusinessError) as raised:
        parse_project(payload)
    return raised.value


@pytest.mark.parametrize(
    ("mutate", "code", "field"),
    [
        (
            lambda payload: payload["site"]["layers"][1].__setitem__("thickness", 0.0),
            "SITE_LAYER_THICKNESS_NON_POSITIVE",
            "site.layers[1].thickness",
        ),
        (
            lambda payload: payload["site"]["layers"][1].__setitem__("vs", -10.0),
            "SITE_LAYER_VS_NON_POSITIVE",
            "site.layers[1].vs",
        ),
        (
            lambda payload: payload["site"]["layers"][2].__setitem__(
                "top_depth",
                payload["site"]["layers"][2]["top_depth"] + 1.0,
            ),
            "SITE_LAYER_DEPTH_DISCONTINUITY",
            "site.layers[2].top_depth",
        ),
        (
            lambda payload: payload["building"]["floors"][2].pop("story_stiffness"),
            "BUILDING_FLOOR_STIFFNESS_MISSING",
            "building.floors[2].story_stiffness",
        ),
        (
            lambda payload: payload["time"]["slices"][3].__setitem__("time", 99.0),
            "TIME_SLICE_OUT_OF_RANGE",
            "time.slices[3].time",
        ),
    ],
)
def test_invalid_projects_have_field_level_codes(raw_project, mutate, code, field):
    payload = copy.deepcopy(raw_project)
    mutate(payload)
    error = _error_code(payload)
    assert error.code == code
    assert error.field == field


def test_unordered_slices_are_sorted_and_reported(raw_project):
    raw_project["time"]["slices"] = [
        {"id": "late", "time": 0.8},
        {"id": "early", "time": 0.1},
        {"id": "middle", "time": 0.45},
    ]
    project = parse_project(raw_project)
    assert [item.id for item in project.time.slices] == ["early", "middle", "late"]
    codes = [item["code"] for item in project.time.sequence_anomalies]
    assert "TIME_SLICE_ORDER_REORDERED" in codes
    assert all(item.sorted_index >= 0 for item in project.time.slices)


def test_large_slice_gap_is_reported(raw_project):
    raw_project["time"]["slices"] = [
        {"id": "a", "time": 0.1},
        {"id": "b", "time": 0.2},
        {"id": "c", "time": 0.3},
        {"id": "d", "time": 1.2},
    ]
    project = parse_project(raw_project)
    codes = [item["code"] for item in project.time.sequence_anomalies]
    assert "TIME_SLICE_LARGE_GAP" in codes

