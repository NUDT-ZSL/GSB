import tempfile
import unittest
from pathlib import Path

from germplasm_pool.analysis import analyze_scenario
from germplasm_pool.generator import generate_scenario
from germplasm_pool.storage import (
    explain_batch,
    explain_request,
    list_runs,
    load_run,
    persist_report,
)


class StorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = generate_scenario(20261208)
        cls.report = analyze_scenario(cls.scenario)
        cls.directory = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.directory.name) / "ledger.sqlite3"
        cls.run_id = persist_report(
            cls.db_path, cls.report, run_id="test-run"
        )

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_round_trip_counts_and_report(self):
        loaded = load_run(self.db_path, self.run_id)
        self.assertEqual(loaded["run"]["scenario_seed"], 20261208)
        self.assertEqual(
            loaded["run"]["overcommit_ratio"], "1.875000"
        )
        self.assertEqual(len(loaded["decisions"]), 8)
        self.assertEqual(len(loaded["retention_events"]), 3)
        self.assertEqual(len(loaded["rejections"]), 4)
        self.assertEqual(
            len(loaded["waterline_snapshots"]), 3 + 8
        )
        self.assertEqual(loaded["run"]["report"], self.report)
        self.assertIsNotNone(loaded["exhaustion"])
        self.assertEqual(
            loaded["exhaustion"]["trigger_ref"], 5
        )
        self.assertTrue(loaded["expansion"]["all_rejected_admitted"])
        self.assertTrue(loaded["incremental"]["consistent"])

    def test_batch_explanation_contains_rejection_basis(self):
        explanation = explain_batch(self.db_path, self.run_id, "B1")
        self.assertEqual(explanation["batch_label"], "B1")
        self.assertEqual(explanation["batch_seq"], 1)
        self.assertEqual(len(explanation["rejections"]), 1)
        rejection = explanation["rejections"][0]
        self.assertEqual(rejection["volume_id"], "VOL-D")
        self.assertEqual(rejection["status"], "REJECT")
        self.assertGreater(rejection["shortfall"], 0)
        self.assertIn("overcommit 1.875000", explanation["reasons"][0])
        self.assertIsNone(explanation["exhaustion_at_batch"])
        self.assertEqual(
            explanation["expansion_trigger"]["exhaustion_trigger_ref"], 5
        )

    def test_request_explanation_has_waterline_snapshot(self):
        explanation = explain_request(self.db_path, self.run_id, 5)
        self.assertEqual(explanation["decision"]["status"], "ADMIT")
        self.assertEqual(explanation["decision"]["margin_after"], 0)
        self.assertEqual(
            explanation["waterline_snapshot"]["margin"], 0
        )
        self.assertEqual(
            explanation["exhaustion"]["trigger_ref"], 5
        )

    def test_repersisting_replaces_run(self):
        persist_report(self.db_path, self.report, run_id=self.run_id)
        loaded = load_run(self.db_path, self.run_id)
        self.assertEqual(len(loaded["decisions"]), 8)
        self.assertEqual(len(loaded["waterline_snapshots"]), 11)
        runs = list_runs(self.db_path)
        self.assertEqual(len(runs), 1)


if __name__ == "__main__":
    unittest.main()
