import numpy as np
import pandas as pd

from battery_anomaly import config, preprocess
from battery_anomaly.features import apply_fallback


def test_missing_then_near_zero_pipeline_rules():
    rng = np.random.default_rng(7)
    n = 24
    frame = pd.DataFrame({
        "cell_id": [f"C{i:03d}" for i in range(1, n + 1)],
        "f_plateau_slope": rng.normal(0.0018, 0.0002, n),
        "f_cc_duration_ratio": rng.normal(0.5, 0.03, n),
        "f_charge_end_temp_rate": rng.normal(-0.05, 0.004, n),
        "f_capacity_fade_rate": np.full(n, -0.008),
        "missing_windows": ["" for _ in range(n)],
    })
    frame.loc[2, "f_cc_duration_ratio"] = np.nan
    filled, flags = apply_fallback(frame)
    assert flags.loc[2, "f_cc_duration_ratio_fallback"] == 1
    assert list(filled.columns[:5]) == ["cell_id", *config.FEATURE_NAMES]

    matrix, result = preprocess.fit_transform(filled)
    assert "f_capacity_fade_rate" in result.near_zero
    idx = result.kept_features.index("f_capacity_fade_rate")
    assert np.all(matrix[:, idx] == 0.0)
    assert result.kept_features == list(config.FEATURE_NAMES)

    matrix2, result2 = preprocess.fit_transform(filled)
    np.testing.assert_array_equal(matrix, matrix2)
    assert result2.kept_features == result.kept_features
