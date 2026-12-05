from __future__ import annotations

from patrol_hint.models import VisionConfig, normalize_direction
from patrol_hint.sightline import SightlineModel


def test_same_cell_is_visible_and_degenerate():
    model = SightlineModel(5, 5, [], VisionConfig())
    result = model.evaluate((2, 2), (2, 2), normalize_direction("E"))
    assert result["visible"] is True
    assert result["reason"] == "SAME_CELL"
    assert result["degenerate"] == "same_cell"


def test_clear_horizontal_ray():
    model = SightlineModel(6, 4, [], VisionConfig())
    result = model.evaluate((1, 2), (5, 2), normalize_direction("E"))
    assert result["visible"] is True
    assert result["blocker"] is None
    assert result["reason"] == "CLEAR"
    assert [item["position"] for item in result["ray"]] == [[2, 2], [3, 2], [4, 2], [5, 2]]


def test_obstruction_reports_cell():
    model = SightlineModel(6, 4, [(3, 2)], VisionConfig())
    result = model.evaluate((1, 2), (5, 2), normalize_direction("E"))
    assert result["visible"] is False
    assert result["reason"] == "OBSTRUCTED"
    assert result["blocker"] == [3, 2]


def test_corner_touch_blocks_with_evidence():
    model = SightlineModel(4, 4, [(1, 0)], VisionConfig(corner_touch_blocks=True))
    result = model.evaluate((0, 0), (1, 1), normalize_direction("SE"))
    assert result["visible"] is False
    assert result["blocker"] == [1, 0]
    assert result["degenerate"] == "corner_touch"
    touched = [cell for cell in result["ray"] if cell["position"] == [1, 0]]
    assert touched and touched[0]["contact"] == "corner_touch"


def test_corner_touch_policy_can_allow_ray():
    model = SightlineModel(4, 4, [(1, 0)], VisionConfig(corner_touch_blocks=False))
    result = model.evaluate((0, 0), (1, 1), normalize_direction("SE"))
    assert result["visible"] is True


def test_out_of_fov_and_range_are_distinct():
    model = SightlineModel(10, 10, [], VisionConfig(range_cells=10.0, half_angle_degrees=30.0))
    fov = model.evaluate((2, 2), (4, 4), normalize_direction("E"))
    assert fov["visible"] is False
    assert fov["reason"] == "OUT_OF_FOV"
    range_model = SightlineModel(10, 10, [], VisionConfig(range_cells=2.0, half_angle_degrees=180.0))
    out_of_range = range_model.evaluate((2, 2), (5, 2), normalize_direction("E"))
    assert out_of_range["visible"] is False
    assert out_of_range["reason"] == "OUT_OF_RANGE"


def test_blocked_target_cell():
    model = SightlineModel(6, 4, [(5, 2)], VisionConfig())
    result = model.evaluate((1, 2), (5, 2), normalize_direction("E"))
    assert result["visible"] is False
    assert result["reason"] == "TARGET_BLOCKED"
    assert result["blocker"] == [5, 2]
