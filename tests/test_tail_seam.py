import numpy as np

from ritual_binaural.acoustics import sabine_rt60, synthesize_tail_stereo
from tests.test_geometry import _room


def test_tail_onset_aligns_with_early_window_cutoff():
    room = _room(window_ms=80.0)
    rt = sabine_rt60(room)
    n_early = int(round(0.08 * room.sample_rate))
    h_l, h_r, meta = synthesize_tail_stereo(room, "s", rt, early_offset_samples=n_early)
    assert h_l.shape == h_r.shape
    # 尾音 IR 前 n_early 个样本严格为零：起始点 == 早期反射窗截断时刻。
    assert np.all(h_l[:n_early] == 0.0)
    assert np.all(h_r[:n_early] == 0.0)
    # 截断点之后确实存在衰减尾音能量。
    assert np.count_nonzero(h_l[n_early:]) > 100
    assert meta["early_offset_samples"] == n_early


def test_tail_reproducible_for_same_room_params():
    room = _room()
    rt = sabine_rt60(room)
    a = synthesize_tail_stereo(room, "s", rt, 100)[0]
    b = synthesize_tail_stereo(room, "s", rt, 100)[0]
    assert np.array_equal(a, b)
    other = synthesize_tail_stereo(room, "different_source", rt, 100)[0]
    assert not np.array_equal(a, other)
