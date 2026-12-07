import numpy as np
import pandas as pd

from battery_anomaly import config, features


def _wave(n=180, seed=1):
    rng = np.random.default_rng(seed)
    t = np.sort(np.linspace(0, 50, n) + rng.normal(0, 0.02, n))
    t[0], t[-1] = 0.0, 50.0
    v = 4.0 - 0.05 * np.linspace(0, 1, n) + rng.normal(0, 0.004, n)
    i = np.full(n, 3.0) + rng.normal(0, 0.01, n)
    temp = 30 + 4 * np.linspace(0, 1, n) + rng.normal(0, 0.1, n)
    return np.column_stack([t, v, i, temp])


def test_resample_deterministic_and_uniform():
    wave = _wave()
    a = features.resample_uniform(wave, grid_size=64)
    b = features.resample_uniform(wave, grid_size=64)
    np.testing.assert_array_equal(a, b)
    dt = np.diff(a[:, 0])
    assert np.allclose(dt, dt[0])
    assert a.shape == (64, 4)


def test_resample_duplicate_timestamps_safe():
    wave = _wave()
    wave[5, 0] = wave[4, 0]
    out = features.resample_uniform(wave, grid_size=32)
    assert np.isfinite(out).all()


def test_fallback_median_then_zero():
    frame = pd.DataFrame({
        "cell_id": ["A", "B", "C"],
        **{name: [1.0, 2.0, 3.0] for name in config.FEATURE_NAMES},
        "missing_windows": ["", "", ""],
    })
    frame.loc[0, "f_plateau_slope"] = np.nan
    filled, flags = features.apply_fallback(frame)
    assert filled.loc[0, "f_plateau_slope"] == 2.5
    assert flags.loc[0, "f_plateau_slope_fallback"] == 1
    assert list(filled.columns[:5]) == ["cell_id", *config.FEATURE_NAMES]

    frame.loc[:, config.FEATURE_NAMES] = np.nan
    filled, flags = features.apply_fallback(frame)
    assert (filled[list(config.FEATURE_NAMES)].to_numpy() == 0.0).all()


def test_extract_cell_missing_segment_marks_nan():
    n_cycles = 6
    wave = {(c, seg): _wave(seed=c * 7 + k)
            for c in range(n_cycles) for k, seg in enumerate(config.SEGMENTS)}
    for c in range(2, n_cycles):
        del wave[(c, "discharge")]
    row = features.extract_cell("C001", wave, n_cycles)
    assert "discharge" in row["missing_windows"]
    assert np.isnan(row["f_capacity_fade_rate"])
    assert np.isfinite(row["f_cc_duration_ratio"])
