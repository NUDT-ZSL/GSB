"""Fast unit tests for UVKernel core contracts (no full pipeline run)."""

from __future__ import annotations

import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from uvkernel.config import default_params, validate_params  # noqa: E402
from uvkernel.errors import PipelineError  # noqa: E402
from uvkernel.flow import estimate_flow_pair  # noqa: E402
from uvkernel.generator import generate_sequence  # noqa: E402
from uvkernel.gesture import segment_gesture  # noqa: E402


def _small_params():
    p = default_params()
    p.update({"seed": 123, "width": 128, "height": 96, "num_frames": 20})
    p["camera"] = {"fx": 160.0, "fy": 160.0, "cx": 64.0, "cy": 48.0}
    return p


def test_generator_shapes_and_determinism():
    p = _small_params()
    a = generate_sequence(p)
    b = generate_sequence(p)
    assert a.frames.shape == (20, 96, 128, 3)
    assert a.frames.dtype == np.uint8
    assert a.flow_true.shape == (19, 96, 128, 2)
    assert a.labels_true.shape == (20, 96, 128)
    assert set(np.unique(a.labels_true).tolist()) <= {0, 1, 2}
    assert a.joints_true.shape == (20, 16, 2)
    assert a.frames.tobytes() == b.frames.tobytes()
    assert a.flow_true.tobytes() == b.flow_true.tobytes()
    assert a.labels_true.tobytes() == b.labels_true.tobytes()
    assert a.gesture_truth["switch_frames"] == [4, 8, 12, 16]


def test_flow_recovers_known_integer_shift():
    rng = np.random.default_rng(7)
    texture = np.clip(rng.normal(128, 40, (80, 112)), 0, 255)
    # True flow (dx=3, dy=2): B[y,x] = A[y-2, x-3].
    sy = np.clip(np.arange(80) - 2, 0, 79)
    sx = np.clip(np.arange(112) - 3, 0, 111)
    shifted = texture[sy[:, None], sx[None, :]]
    flow, conf = estimate_flow_pair(texture, shifted, 4, 8)
    dx_mode = int(np.bincount(flow[..., 0].ravel() + 8, minlength=17).argmax()) - 8
    dy_mode = int(np.bincount(flow[..., 1].ravel() + 8, minlength=17).argmax()) - 8
    assert (dx_mode, dy_mode) == (3, 2)
    assert conf.shape == (80, 112) and conf.min() >= 0 and conf.max() <= 1


def test_validation_error_codes():
    p = default_params()
    p["camera"] = {"fx": 320.0}
    with pytest.raises(PipelineError) as ei:
        validate_params(p)
    assert ei.value.code == "E_CAMERA_PARAMS_MISSING"
    with pytest.raises(PipelineError) as ei2:
        validate_params(default_params(), actual_frame_hw=(100, 100))
    assert ei2.value.code == "E_FRAME_SIZE_MISMATCH"


def test_gesture_segmentation_on_synthetic_trajectory():
    n = 41
    switches = [8, 16, 24, 32]
    # Piecewise linear hand path with constant directions and speed ~4 px/frame.
    pts = np.zeros((n, 2))
    segments = [
        (0, 8, np.array([0.0, 0.0])),
        (8, 16, np.array([0.0, -4.0])),    # up
        (16, 24, np.array([-4.0, 0.5])),   # left
        (24, 32, np.array([4.0, 0.0])),    # right
        (32, 40, np.array([0.0, 4.0])),    # down
    ]
    for start, end, vel in segments:
        for t in range(start, end):
            pts[t + 1] = pts[t] + vel
    result = segment_gesture(pts, default_params(),
                              truth_switches=switches, tolerance=2)
    assert result["all_truth_switches_matched"] is True
    assert len(result["phases"]) == 5
    directions = [ph["dominant_direction"] for ph in result["phases"]]
    assert directions[1] == "up"
    assert directions[2] == "left"
    assert directions[3] == "right"
    assert directions[4] == "down"
    assert len(result["phase_sequence"]) == n
