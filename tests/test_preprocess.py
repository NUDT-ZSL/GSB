import numpy as np
import pandas as pd

from battery_anomaly import config, preprocess


def _frame():
    rng = np.random.default_rng(0)
    data = {name: rng.normal(size=40) for name in config.FEATURE_NAMES}
    data["f_cc_duration_ratio"] = data["f_plateau_slope"] * 2.0 + 1e-12
    data["cell_id"] = [f"C{i:03d}" for i in range(40)]
    return pd.DataFrame(data)


def test_robust_standardize_near_zero_variance():
    frame = _frame()
    frame["f_capacity_fade_rate"] = 0.5
    matrix, result = preprocess.fit_transform(frame)
    assert "f_capacity_fade_rate" in result.near_zero
    idx = config.FEATURE_NAMES.index("f_capacity_fade_rate")
    kept_idx = [config.FEATURE_NAMES.index(n) for n in result.kept_features]
    if idx in kept_idx:
        assert np.all(matrix[:, kept_idx.index(idx)] == 0.0)


def test_redundancy_keeps_stable_order():
    matrix, result = preprocess.fit_transform(_frame())
    assert "f_cc_duration_ratio" not in result.kept_features
    assert "f_plateau_slope" in result.kept_features
    assert result.kept_features == [n for n in config.FEATURE_NAMES
                                    if n in result.kept_features]
    assert result.dropped_pairs[0]["abs_corr"] > config.CORR_THRESHOLD


def test_repeated_fit_bit_identical():
    frame = _frame()
    m1, r1 = preprocess.fit_transform(frame)
    m2, r2 = preprocess.fit_transform(frame)
    np.testing.assert_array_equal(m1, m2)
    assert r1.kept_features == r2.kept_features
