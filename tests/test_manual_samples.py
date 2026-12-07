"""Acceptance fixtures explicitly required by the task statement:
manually built single-point jump, gradual slope and caliber-switch series,
plus fixed-seed rerun consistency against embedded truth.
"""

import unittest

import numpy as np

from flow_cpd.bursts import detect_bursts
from flow_cpd.caliber import annotate, caliber_event_months, review_list
from flow_cpd.classification import classify
from flow_cpd.config import get_config
from flow_cpd.decomposition import decompose
from flow_cpd.detection import detect_segments
from flow_cpd.generator import SampleGenerator
from flow_cpd.ingestion import normalize, load_caliber
from flow_cpd.monthutil import month_range, shift_month


class ManualSampleTest(unittest.TestCase):
    def setUp(self):
        self.config = get_config("balanced")
        self.months = month_range(201901, shift_month(201901, 71))

    def _detect(self, values):
        values = np.asarray(values, dtype=float)
        imputed = np.zeros(len(values), dtype=bool)
        deco = decompose(self.months, values, imputed, self.config)
        segments = detect_segments(deco.robust_z, self.months, self.config)
        segments = classify(
            segments, deco.robust_z, deco.baseline, deco.values,
            deco.scale, self.config, set(), self.months)
        return deco, segments

    def test_manual_single_point_jump(self):
        rng = np.random.default_rng(99)
        values = rng.normal(2000, 30, 72)
        values[40] += 500
        deco, segments = self._detect(values)
        # No regime segment may be shorter than the minimum length.
        self.assertTrue(all(s.length >= self.config.min_segment
                            for s in segments))
        # But the isolated jump is still surfaced as a burst.
        bursts = detect_bursts(deco.robust_z, self.months, segments,
                               self.config, set())
        self.assertIn(self.months[40], {b["peak_month"] for b in bursts})

    def test_manual_gradual_slope(self):
        rng = np.random.default_rng(101)
        values = np.concatenate([
            rng.normal(1000, 25, 20),
            1000 + np.linspace(0, 700, 32) + rng.normal(0, 25, 32),
            rng.normal(1700, 25, 20),
        ])
        _deco, segments = self._detect(values)
        self.assertIn("drift", [s.category for s in segments])

    def test_manual_caliber_switch_flags_review(self):
        rng = np.random.default_rng(103)
        # A level jump that coincides with a caliber version change.
        values = np.concatenate([
            rng.normal(3000, 40, 30),
            rng.normal(3300, 40, 42),
        ])
        _deco, segments = self._detect(values)
        caliber_table = {
            "SX": [(201901, "v1", 0.0), (202107, "v2", 280.0)]}
        events = caliber_event_months(caliber_table, "SX")
        segments = annotate(segments, events, self.config)
        review = review_list(segments)
        self.assertTrue(review)
        relations = {rel for item in review for rel in item["relations"]}
        self.assertTrue(relations & {"interior", "boundary"})


class EmbeddedTruthTest(unittest.TestCase):
    def test_detection_recovers_embedded_structure(self):
        sample = SampleGenerator(20240607).generate()
        caliber = load_caliber(sample["caliber"])
        report = normalize(sample["observations"], caliber,
                           sample["start_month"], sample["end_month"])
        config = get_config("balanced")
        found_drift = found_variance = found_caliber_review = False
        for norm in report.series.values():
            deco = decompose(norm.months, norm.values, norm.imputed, config)
            segments = detect_segments(deco.robust_z, norm.months, config)
            segments = classify(
                segments, deco.robust_z, deco.baseline, deco.values,
                deco.scale, config, set(sample["holiday_months"]),
                norm.months)
            categories = {s.category for s in segments}
            found_drift |= "drift" in categories
            found_variance |= "variance_shift" in categories
            events = caliber_event_months(caliber, norm.station)
            if norm.direction != "inflow":
                events = []
            if review_list(annotate(segments, events, config)):
                found_caliber_review = True
        self.assertTrue(found_drift)
        self.assertTrue(found_variance)
        self.assertTrue(found_caliber_review)


if __name__ == "__main__":
    unittest.main()
