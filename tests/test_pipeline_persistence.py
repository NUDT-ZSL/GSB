import json
import os
import tempfile
import unittest

from flow_cpd.caliber import annotate, review_list
from flow_cpd.config import get_config
from flow_cpd.persistence import connect, read_back
from flow_cpd.pipeline import run_pipeline, read_batch


class CaliberSwitchTest(unittest.TestCase):
    def test_interior_and_boundary_relations_distinguished(self):
        config = get_config("balanced")

        class FakeSeg:
            def __init__(self, start_month, end_month):
                self.start_month = start_month
                self.end_month = end_month
                self.caliber_matches = []
                self.category = "stable"
                self.anomaly_score = 0.0
                self.index = 0

        interior = FakeSeg(202001, 202212)
        boundary = FakeSeg(202106, 202312)
        events = [(202106, "v2", 200.0)]
        annotate([interior, boundary], events, config)
        self.assertEqual(interior.caliber_matches[0]["relation"], "interior")
        self.assertEqual(boundary.caliber_matches[0]["relation"], "boundary")
        review = review_list([interior, boundary])
        self.assertEqual(len(review), 2)


class PipelinePersistenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "test.sqlite")
        self.result = run_pipeline(
            seed=20240607, db_path=self.db,
            batch_id="b1", out_dir=self.tmp.name, write_files=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_seed_rerun_is_identical(self):
        rerun = run_pipeline(
            seed=20240607, db_path=os.path.join(self.tmp.name, "b2.sqlite"),
            batch_id="b2", out_dir=self.tmp.name, write_files=False)
        self.assertEqual(
            json.dumps(self.result["per_series"], sort_keys=True),
            json.dumps(rerun["per_series"], sort_keys=True))

    def test_segments_persisted_and_read_back(self):
        payload = read_batch(self.db, "b1")
        self.assertTrue(payload["segments"])
        first = payload["segments"][0]
        self.assertIn("classification_evidence", first)
        self.assertIn("caliber_matches", first)
        self.assertFalse(first["needs_recheck"])

    def test_stale_caliber_flags_recheck(self):
        # Build an updated caliber table with a changed inflow shift.
        updated_caliber = [
            {"station": "ST01", "effective_month": 201901,
             "version": "v1", "inflow_shift": 0.0},
            {"station": "ST01", "effective_month": 202106,
             "version": "v2", "inflow_shift": 999.0},
        ]
        payload = read_back(connect(self.db), "b1", updated_caliber)
        self.assertIn("ST01", payload["stale_stations"])
        st01 = [s for s in payload["segments"] if s["station"] == "ST01"]
        self.assertTrue(all(s["needs_recheck"] for s in st01))

    def test_sensitivity_comparison_present(self):
        for key, comp in self.result["sensitivity"].items():
            self.assertEqual(
                set(comp["segment_counts"]), {"high", "balanced", "low"})
            self.assertIn(comp["recommended"], {"balanced", "low"})
            self.assertIn("stability", comp)
        summary = self.result["sensitivity_summary"]
        self.assertTrue(summary["most_sensitive_series"])
        self.assertIn(summary["recommended_preset"], {"balanced", "low"})
        self.assertEqual(
            len(summary["spread_ranking"]), len(self.result["sensitivity"]))

    def test_truth_available_for_side_by_side(self):
        self.assertTrue(self.result["truth_segments"])
        self.assertTrue(self.result["truth_bursts"])


if __name__ == "__main__":
    unittest.main()
