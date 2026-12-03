"""Fast focused tests for the deterministic core (run with pytest)."""

from __future__ import annotations

import numpy as np
import pytest

from app.config import CompletionParams
from app.detect import detect_gaps
from app.errors import BusinessError
from app.generator import generate_bundle
from app.masking import validate_intervals
from app.pipeline import run_completion_once
from app.score import compare_completions


def test_interval_validation_codes():
    assert validate_intervals(10, [[0, 2], [4, 6]]) == [(0, 2), (4, 6)]
    with pytest.raises(BusinessError) as exc:
        validate_intervals(10, [[1, 3], [2, 4]])
    assert exc.value.code == "MASK_INTERVAL_OVERLAP"
    with pytest.raises(BusinessError) as exc:
        validate_intervals(10, [[5, 2]])
    assert exc.value.code == "MASK_INTERVAL_REVERSED"
    with pytest.raises(BusinessError) as exc:
        validate_intervals(10, [[0, 10]])
    assert exc.value.code == "MASK_FRAME_OUT_OF_RANGE"


def test_generator_byte_deterministic_and_detects(tmp_path):
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    bundle_a = generate_bundle(seed=7, scenario="custom", n_frames=16,
                               intervals=[[5, 6]], out_dir=dir_a)
    bundle_b = generate_bundle(seed=7, scenario="custom", n_frames=16,
                               intervals=[[5, 6]], out_dir=dir_b)
    for name in ("frames.npy", "mask.npy", "truth.json"):
        assert (dir_a / name).read_bytes() == (dir_b / name).read_bytes()

    params = CompletionParams(seed=7).validate()
    segments, report = detect_gaps(bundle_a["frames"], bundle_a["mask"], params)
    assert len(segments) == 1
    seg = segments[0]
    assert (seg.start, seg.end, seg.length) == (5, 6, 2)
    assert seg.branch == "short"
    assert seg.before_refs == [3, 4] and seg.after_refs == [7, 8]
    assert report["sharpness"][5] == 0.0 and report["sharpness"][6] == 0.0


def test_completion_recovers_clean_frames(tmp_path):
    bundle = generate_bundle(seed=11, scenario="custom", n_frames=18,
                            intervals=[[8, 12]], out_dir=tmp_path / "ds")
    params = CompletionParams(seed=11).validate()
    segments, _ = detect_gaps(bundle["frames"], bundle["mask"], params)
    seg = segments[0]
    assert seg.branch == "long" and seg.step == 2.0
    first = run_completion_once(bundle["frames"], bundle["mask"], seg, params)
    second = run_completion_once(bundle["frames"], bundle["mask"], seg, params)
    assert np.array_equal(first["completed"], second["completed"])
    assert np.array_equal(first["completed"], bundle["clean_frames"][8:13])
    assert first["result"].verdict == "pass"
    assert first["result"].anomaly_frames == []


def test_compare_locates_first_mismatch():
    a = np.zeros((3, 8, 8, 3), dtype=np.uint8)
    b = a.copy()
    b[2] = 1
    report = compare_completions(
        start_frame=40, completed_a=a,
        scores_a=[{"anomaly": False}] * 3, anomalies_a=[],
        completed_b=b,
        scores_b=[{"anomaly": False}] * 3, anomalies_b=[],
    )
    assert report["consistent"] is False
    assert report["first_mismatch_frame"] == 42


def test_params_reject_bad_weights():
    with pytest.raises(BusinessError) as exc:
        CompletionParams(w_appearance=0.0, w_motion=0.0).validate()
    assert exc.value.code == "PARAM_INVALID"
