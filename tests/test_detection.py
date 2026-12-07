import unittest

import numpy as np

from flow_cpd.bursts import detect_bursts
from flow_cpd.classification import classify
from flow_cpd.config import get_config
from flow_cpd.decomposition import decompose
from flow_cpd.detection import detect_segments
from flow_cpd.monthutil import month_range, shift_month


def _months(n=72, start=201901):
    return month_range(start, shift_month(start, n - 1))


class DetectionTest(unittest.TestCase):
    def setUp(self):
        self.config = get_config("balanced")
        self.months = _months()

    def _run(self, values):
        values = np.asarray(values, dtype=float)
        imputed = np.zeros(len(values), dtype=bool)
        deco = decompose(self.months, values, imputed, self.config)
        segments = detect_segments(deco.robust_z, self.months, self.config)
        segments = classify(
            segments, deco.robust_z, deco.baseline, deco.values,
            deco.scale, self.config, set(), self.months)
        return deco, segments

    def test_variance_change_with_flat_mean_is_detected(self):
        rng = np.random.default_rng(7)
        values = np.concatenate([
            rng.normal(1000, 40, 36),
            rng.normal(1000, 130, 36),
        ])
        _deco, segments = self._run(values)
        boundaries = [s.start_month for s in segments]
        self.assertGreaterEqual(len(segments), 2)
        # A change point should appear near month index 36 (202112/202201).
        self.assertTrue(any(202110 <= m <= 202203 for m in boundaries[1:]))
        categories = [s.category for s in segments]
        self.assertIn("variance_shift", categories)

    def test_single_outlier_does_not_create_short_segment(self):
        rng = np.random.default_rng(11)
        values = rng.normal(1000, 40, 72)
        values[30] += 400  # isolated one-month spike
        _deco, segments = self._run(values)
        for seg in segments:
            self.assertGreaterEqual(seg.length, self.config.min_segment)

    def test_single_outlier_reported_as_burst(self):
        rng = np.random.default_rng(11)
        values = rng.normal(1000, 40, 72)
        values[30] += 400
        deco, segments = self._run(values)
        bursts = detect_bursts(deco.robust_z, self.months, segments,
                               self.config, set())
        peak_months = {b["peak_month"] for b in bursts}
        self.assertIn(self.months[30], peak_months)

    def test_gradual_drift_classified(self):
        rng = np.random.default_rng(23)
        flat = rng.normal(1000, 30, 24)
        drift = 1000 + np.linspace(0, 900, 30) + rng.normal(0, 30, 30)
        tail = rng.normal(1900, 30, 18)
        values = np.concatenate([flat, drift, tail])
        _deco, segments = self._run(values)
        self.assertIn("drift", [s.category for s in segments])

    def test_level_shift_segment_has_evidence(self):
        rng = np.random.default_rng(31)
        values = np.concatenate([
            rng.normal(1000, 40, 36),
            rng.normal(1400, 40, 36),
        ])
        _deco, segments = self._run(values)
        self.assertGreaterEqual(len(segments), 2)
        for seg in segments:
            self.assertIn("thresholds", seg.classification_evidence)

    def test_residual_scale_reproducible(self):
        rng = np.random.default_rng(3)
        values = rng.normal(1000, 50, 72)
        deco_a = self._run(values)[0]
        deco_b = self._run(values)[0]
        self.assertAlmostEqual(deco_a.scale, deco_b.scale)
        np.testing.assert_allclose(deco_a.robust_z, deco_b.robust_z)


if __name__ == "__main__":
    unittest.main()
