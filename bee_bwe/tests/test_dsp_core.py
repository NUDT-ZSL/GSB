"""DSP 核心单元测试：COLA、分帧网格、整数刻度 f0 消歧、逐字段确定性。"""

from __future__ import annotations

import numpy as np

from bee_bwe.config import _validate_frame_config
from bee_bwe.envelope import build_frame_model
from bee_bwe.framing import check_ola_cola, frame_starts, grid_length, sqrt_periodic_hann
from bee_bwe.gen import default_frame_config


def _cfg():
    return _validate_frame_config(default_frame_config())


def _harmonic_frame(f0: int, n_frame: int = 800, orders: int = 13, bright: float = -0.7):
    t = np.arange(n_frame) / 8000.0
    signal = np.zeros(n_frame)
    for order in range(1, orders + 1):
        amp = 0.12 * order ** bright
        signal += amp * np.cos(2 * np.pi * f0 * order * t)
    window = sqrt_periodic_hann(n_frame)
    return np.fft.rfft(signal * window)


def test_cola_reports() -> None:
    ok = check_ola_cola("sqrt_periodic_hann", 1600, 800)
    assert ok.ok
    assert ok.max_relative_deviation < 1e-8
    bad = check_ola_cola("hamming", 1600, 800)
    assert not bad.ok
    rect = check_ola_cola("rectangular", 1600, 800)
    assert rect.ok


def test_frame_grid_math() -> None:
    starts = frame_starts(64000, 800, 400)
    assert len(starts) == 159
    assert int(starts[-1]) == 63200
    assert grid_length(len(starts), 800, 400) == 64000


def test_f0_estimation_resolves_octave_ambiguity() -> None:
    cfg = _cfg()
    for f0 in (120, 220, 240, 260):
        spectrum = _harmonic_frame(f0, orders=min(28, int(3400 // f0)))
        model = build_frame_model(0, spectrum, cfg)
        assert model.f0_hz == f0, f"f0={f0} 被估计为 {model.f0_hz}"
        assert model.harmonic_match_count >= 3
        assert all(p.freq_hz % cfg.frequency_scale_hz == 0 for p in model.peaks)


def test_frame_model_repeat_field_identical() -> None:
    cfg = _cfg()
    spectrum = _harmonic_frame(240, orders=14)
    model_a = build_frame_model(7, spectrum, cfg)
    model_b = build_frame_model(7, spectrum, cfg)
    assert model_a.mapping_record() == model_b.mapping_record()
    assert np.array_equal(model_a.env_high_curve, model_b.env_high_curve)
    assert np.array_equal(model_a.env_low_curve, model_b.env_low_curve)
    assert np.array_equal(model_a.high_spectrum, model_b.high_spectrum)
    assert [line.as_dict() for line in model_a.high_lines] == [
        line.as_dict() for line in model_b.high_lines
    ]


def test_mapping_ratio_is_band_center_ratio() -> None:
    cfg = _cfg()
    model = build_frame_model(0, _harmonic_frame(120, orders=24), cfg)
    assert np.isclose(model.mapping_ratio, 5500.0 / 1700.0)
    record = model.mapping_record()
    assert record["frequency_scale_hz"] == 10
    assert record["mapping_rule"].startswith("harmonic_series_continuation")
