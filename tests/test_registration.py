"""Req 1: registration, maps and residual-based offset localisation."""

import math

import numpy as np

from acoustic_inspector.generator import generate_survey
from acoustic_inspector.registration import register_survey


def _expected_inverse_transform():
    theta = math.radians(4.0)
    c, s = math.cos(theta), math.sin(theta)
    # inverse of x_arr = R x_plan + t with t = (12, 7)
    return np.array(
        [[c, s, -(12 * c + 7 * s)], [-s, c, -(-12 * s + 7 * c)]]
    )


def test_clean_survey_residuals_are_tiny():
    result = register_survey(generate_survey(seed=7))
    assert result.stats["max_m"] < 0.01
    assert result.outliers == []
    matrix = np.array(result.transform)
    np.testing.assert_allclose(matrix, _expected_inverse_transform(), atol=1e-3)


def test_maps_are_regular_plan_frame_grids():
    survey = generate_survey(seed=7)
    result = register_survey(survey)
    maps = result.maps
    assert maps.spl.shape == (61, 81)
    assert maps.bands.shape == (20, 61, 81)
    assert abs(maps.grid_x[1] - maps.grid_x[0] - 0.1) < 1e-9
    # SPL map follows the interpolated point field, not a constant.
    assert maps.spl.std() > 0.1


def test_single_point_offset_is_localised_not_absorbed():
    survey = generate_survey(
        seed=7, inject_offset={"point_id": "p_0043", "dx": 0.9, "dy": -0.6}
    )
    result = register_survey(survey)
    # residual statistics clearly rise
    assert result.stats["max_m"] > 0.5
    assert result.stats["std_m"] > 0.01
    # the injected point is identified
    assert result.outliers == ["p_0043"]
    flagged = [r for r in result.residuals if r["flagged"]]
    assert [r["point_id"] for r in flagged] == ["p_0043"]
    # the transform is not distorted by the offset point
    matrix = np.array(result.transform)
    np.testing.assert_allclose(matrix, _expected_inverse_transform(), atol=1e-2)
