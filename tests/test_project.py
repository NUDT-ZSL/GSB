from __future__ import annotations

import pytest

from diveplan.errors import BusinessError
from diveplan.fields import (
    grade_for,
    interpolate_route_position,
    raw_visible_range,
    turbidity_sample,
    visual_distance,
    visibility_band_for,
)
from diveplan.generate import generate_project
from diveplan.simulate import simulate_project
from diveplan.util import canonical_dumps
from diveplan.validate import validate_project


def _make_route_gap(project):
    project["route"]["segments"][1]["start_s"] = 190.0
    project["route"]["segments"][1]["samples"][0]["t_s"] = 190.0


def test_generation_is_deterministic():
    first = generate_project()
    second = generate_project()
    assert canonical_dumps(first) == canonical_dumps(second)
    assert first["seed"] == 20251130
    validate_project(first)


def test_simulation_deterministic():
    project = generate_project()
    first = simulate_project(project)
    second = simulate_project(generate_project())
    assert canonical_dumps(first) == canonical_dumps(second)


@pytest.mark.parametrize(
    "mutator, expected_code",
    [
        (lambda p: p.__setitem__("schema_version", "9.9"), "DIVE-E002"),
        (
            lambda p: p["terrain"]["grid"]["depth_m"][0].pop(),
            "DIVE-E003",
        ),
        (
            lambda p: p["actions"][2].__setitem__("segment_id", "S99"),
            "DIVE-E004",
        ),
        (
            lambda p: p["actions"][1].__setitem__("id", "A1"),
            "DIVE-E005",
        ),
        (
            lambda p: p["route"]["segments"][0]["samples"][0].__setitem__(
                "depth_m", 30.0
            ),
            "DIVE-E006",
        ),
        (
            lambda p: p["route"]["segments"][0]["samples"][1].__setitem__(
                "t_s", 0.0
            ),
            "DIVE-E007",
        ),
        (
            _make_route_gap,
            "DIVE-E008",
        ),
        (
            lambda p: p["events"][2].__setitem__("start_s", 350.0),
            "DIVE-E009",
        ),
        (
            lambda p: p["water"].__setitem__("max_visual_distance_m", -1.0),
            "DIVE-E010",
        ),
        (
            lambda p: p["actions"][1].__setitem__("t_s", 200.0),
            "DIVE-E011",
        ),
        (
            lambda p: p["revisions"][0].__setitem__("target_id", "S99"),
            "DIVE-E012",
        ),
    ],
)
def test_validation_business_error_codes(mutator, expected_code):
    project = generate_project()
    mutator(project)
    with pytest.raises(BusinessError) as error:
        validate_project(project)
    assert error.value.code == expected_code


def test_event_boundaries_are_half_open():
    project = generate_project()
    segment_s2 = next(s for s in project["route"]["segments"] if s["id"] == "S2")
    x, y, depth = interpolate_route_position(segment_s2, 360.0)

    just_before = turbidity_sample(project, x, y, depth, 359.999)
    at_boundary = turbidity_sample(project, x, y, depth, 360.0)
    assert "EV_DEEP_A" in just_before["events_active"]
    assert "EV_DEEP_A" not in at_boundary["events_active"]
    assert just_before["concentration_ntu"] > at_boundary["concentration_ntu"] + 5.0

    x, y, depth = interpolate_route_position(segment_s2, 300.0)
    before_mid_end = turbidity_sample(project, x, y, depth, 299.999)
    at_mid_end = turbidity_sample(project, x, y, depth, 300.0)
    assert "EV_MID_IN" in before_mid_end["events_active"]
    assert "EV_MID_IN" not in at_mid_end["events_active"]

    segment_s1 = next(s for s in project["route"]["segments"] if s["id"] == "S1")
    x, y, depth = interpolate_route_position(segment_s1, 180.0)
    before_start = turbidity_sample(project, x, y, depth, 179.999)
    at_start = turbidity_sample(project, x, y, depth, 180.0)
    assert "EV_MID_IN" not in before_start["events_active"]
    assert "EV_MID_IN" in at_start["events_active"]


def test_visibility_monotonic_in_depth_and_turbidity():
    project = generate_project()
    water = project["water"]
    fixed_depth = 12.0
    distances = [
        raw_visible_range(concentration, fixed_depth, water)
        for concentration in [0, 5, 10, 20, 30, 60]
    ]
    assert all(b <= a + 1e-12 for a, b in zip(distances, distances[1:]))

    fixed_turbidity = 20.0
    depth_distances = [
        raw_visible_range(fixed_turbidity, depth, water)
        for depth in [0, 5, 10, 20, 30, 40]
    ]
    assert all(b <= a + 1e-12 for a, b in zip(depth_distances, depth_distances[1:]))

    simulation = simulate_project(project)
    assert simulation["monotonicity"]["pass"] is True
    assert simulation["monotonicity"]["violations"] == []
    assert visual_distance(20.0, 12.0, water) <= visual_distance(0.0, 12.0, water)
    assert visual_distance(20.0, 20.0, water) <= visual_distance(20.0, 5.0, water)


def test_grade_and_visibility_band_boundaries_are_inclusive():
    project = generate_project()
    thresholds = project["water"]["grade_thresholds"]
    assert grade_for(4.0, thresholds) == "clear"
    assert grade_for(4.000001, thresholds) == "slight"
    assert grade_for(10.0, thresholds) == "slight"
    assert grade_for(35.0, thresholds) == "high"
    assert grade_for(35.000001, thresholds) == "severe"

    bands = project["water"]["visibility_bands"]
    assert visibility_band_for(18.0, bands) == "excellent"
    assert visibility_band_for(17.999, bands) == "good"
    assert visibility_band_for(6.0, bands) == "fair"
    assert visibility_band_for(0.0, bands) == "near_zero"


def test_cause_priority_when_all_three_boundaries_met():
    project = generate_project()
    simulation = simulate_project(project)
    actions = {action["id"]: action for action in simulation["actions"]}
    action = actions["A4"]
    cause = action["cause"]
    assert action["pass"] is False
    assert cause["boundary_flags"] == {
        "turbidity": True,
        "depth": True,
        "heading": True,
    }
    assert cause["main"] == "turbidity"
    assert cause["secondary"] == ["depth", "heading"]
    assert cause["main_label"] == "浑浊不足"
    assert "浑浊不足 > 深度超限 > 朝向背向" in cause["basis"]


def test_actions_have_reference_distance_and_basis():
    project = generate_project()
    simulation = simulate_project(project)
    assert len(simulation["actions"]) == len(project["actions"])
    for action in simulation["actions"]:
        assert "reference_distance_m" in action
        assert len(action["judgment_basis"]) == 3 or (
            action["pass"] and len(action["judgment_basis"]) == 4
        )
        if not action["pass"]:
            assert (action["cause"] or {}).get("main") in {
                "turbidity",
                "depth",
                "heading",
                "reference_distance",
            }
