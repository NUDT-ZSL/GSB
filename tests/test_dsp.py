import numpy as np

from ritual_binaural.dsp import (
    overlap_save_convolve,
    pan_direct_stereo,
    pearson_correlation,
    segment_energy_distribution,
)
from tests.test_geometry import _room


def test_overlap_save_matches_numpy_small_and_long():
    rng = np.random.default_rng(0)
    x = rng.standard_normal(1000)
    h = rng.standard_normal(37)
    assert np.allclose(overlap_save_convolve(x, h, block_new=64), np.convolve(x, h), atol=1e-10)

    x2 = rng.standard_normal(20000)
    h2 = rng.standard_normal(5000) * 0.01
    y = overlap_save_convolve(x2, h2, block_new=256)
    ref = np.convolve(x2, h2)
    assert y.shape == ref.shape
    assert np.max(np.abs(y - ref)) < 1e-8


def test_overlap_save_impulse_and_gain():
    x = np.array([1.0, 2.0, 3.0, 4.0])
    h = np.array([0.5, 0.5])
    y = overlap_save_convolve(x, h)
    assert np.allclose(y, np.convolve(x, h))
    assert np.allclose(overlap_save_convolve(x, np.array([2.0])), 2.0 * x)


def test_pan_ild_sign_and_center_correlation():
    room = _room()
    tone = np.sin(2 * np.pi * 440 * np.arange(48000) / 48000)
    right = pan_direct_stereo(tone, 30.0, room)
    left = pan_direct_stereo(tone, -30.0, room)
    assert right[2]["ild_db_right_minus_left"] > 0
    assert left[2]["ild_db_right_minus_left"] < 0
    assert np.sqrt(np.mean(right[1] ** 2)) > np.sqrt(np.mean(right[0] ** 2))
    assert np.sqrt(np.mean(left[0] ** 2)) > np.sqrt(np.mean(left[1] ** 2))
    center = pan_direct_stereo(tone, 0.0, room)
    assert center[2]["itd_s"] == 0.0
    assert pearson_correlation(center[0], center[1]) > 0.999


def test_correlation_and_segments():
    a = np.random.default_rng(1).standard_normal(48000)
    assert abs(pearson_correlation(a, a) - 1.0) < 1e-12
    assert pearson_correlation(np.zeros(100), np.ones(100)) == 0.0
    stereo = np.stack([a, np.random.default_rng(2).standard_normal(48000)])
    segs = segment_energy_distribution(stereo, 48000, segment_count=8)
    assert len(segs) == 8
    assert abs(sum(s["energy_share"] for s in segs) - 1.0) < 1e-6
