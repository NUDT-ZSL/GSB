from __future__ import annotations

import numpy as np
import pytest

from buoy_diag.geometry import (
    E_GEOM,
    GeometryError,
    distort_points,
    undistort_image,
    undistort_points,
)


CALIB = {
    "fx": 550.0,
    "fy": 545.0,
    "cx": 320.0,
    "cy": 240.0,
    "k1": 0.082,
    "k2": -0.016,
}


def test_known_distortion_corrects_control_points_within_tolerance():
    truth = np.array(
        [
            [80.0, 70.0],
            [320.0, 80.0],
            [560.0, 65.0],
            [100.0, 410.0],
            [330.0, 380.0],
            [570.0, 420.0],
        ]
    )
    distorted = distort_points(truth, CALIB)
    corrected, info = undistort_points(distorted, CALIB, return_info=True)
    errors = np.linalg.norm(corrected - truth, axis=1)
    assert float(np.max(errors)) <= 0.5
    assert info["max_radial_error_normalized"] < 1e-9


def test_correction_and_residual_are_pixel_reproducible():
    rng = np.random.default_rng(2026)
    image = rng.integers(0, 256, size=(120, 160), dtype=np.uint8)
    first, residual_first = undistort_image(image, CALIB, return_residual=True)
    second, residual_second = undistort_image(image, CALIB, return_residual=True)
    assert np.array_equal(first, second)
    assert np.array_equal(residual_first, residual_second)
    assert residual_first.shape == image.shape
    assert float(np.max(residual_first)) < 1e-5


@pytest.mark.parametrize("bad_key", ["fx", "fy", "cx", "cy", "k1"])
def test_missing_calibration_parameter_returns_e_geom_with_name(bad_key):
    bad = dict(CALIB)
    bad.pop(bad_key)
    with pytest.raises(GeometryError) as caught:
        undistort_points([[10.0, 20.0]], bad)
    assert caught.value.code == E_GEOM
    assert caught.value.parameter == bad_key


def test_zero_and_nonmonotonic_distortion_are_degenerate():
    with pytest.raises(GeometryError) as zero:
        undistort_points([[10.0, 20.0]], {**CALIB, "k1": 0.0, "k2": 0.0})
    assert zero.value.code == E_GEOM
    with pytest.raises(GeometryError) as nonmonotonic:
        undistort_points([[10.0, 20.0]], {**CALIB, "k1": -2.0, "k2": 0.0})
    assert nonmonotonic.value.code == E_GEOM
