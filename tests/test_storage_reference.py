from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from speech_batch.generator import generate_events, inject_bad_samples
from speech_batch.reference import verify_result_dict
from speech_batch.scheduler import Scheduler
from speech_batch.storage import SQLiteStore

from tests.helpers import config


class StorageAndReferenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "runs.sqlite"
        self.config = config(cost_limit=35, drain_windows=2)
        self.events = inject_bad_samples(
            generate_events(seed=2026, count=36, window_length=10), self.config
        )
        self.result = Scheduler(self.config).run(self.events, seed=2026)
        self.store = SQLiteStore(self.db_path)
        self.store.save_run(self.result)
        self.result_dict = self.result.to_dict()

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_reference_recomputation_passes(self) -> None:
        report = verify_result_dict(self.result_dict)
        self.assertEqual(report["status"], "PASS", report)
        self.assertEqual(report["checked_batches"], len(self.result.batches))

    def test_query_job_matches_run_output(self) -> None:
        decision = next(
            item
            for item in self.result.decisions
            if item.outcome == "DEFERRED_THEN_SCHEDULED"
        )
        payload = self.store.query_job(decision.job_id)
        self.assertTrue(payload["found"])
        self.assertEqual(payload["decision"], decision.to_dict())
        self.assertIsNotNone(payload["target_batch"])
        self.assertEqual(payload["target_batch"]["batch_id"], decision.target_batch_id)
        breakdown = payload["target_batch_member_cost_breakdown"]
        total = sum(item["cost_allocation"] for item in breakdown)
        self.assertAlmostEqual(total, payload["target_batch"]["fill_cost"])
        self.assertEqual(
            [item["job_id"] for item in breakdown],
            payload["target_batch"]["job_order"],
        )

    def test_query_bad_job_returns_validation_code_and_id(self) -> None:
        issue = next(
            item
            for item in self.result.validation_errors
            if item.error_code == "E_NEGATIVE_DURATION"
        )
        payload = self.store.query_job(issue.job_id)
        self.assertTrue(payload["found"])
        self.assertEqual(payload["decision"]["outcome"], "REJECTED")
        self.assertEqual(payload["decision"]["validation_error_code"], "E_NEGATIVE_DURATION")
        self.assertEqual(payload["validation_errors"][0]["job_id"], issue.job_id)

    def test_query_window_matches_batches_and_candidates(self) -> None:
        self.assertGreater(len(self.result.batches), 0)
        window_no = self.result.batches[0].window_no
        payload = self.store.query_window(window_no)
        expected_batches = [
            batch.to_dict()
            for batch in self.result.batches
            if batch.window_no == window_no
        ]
        expected_candidates = [
            candidate.to_dict()
            for candidate in self.result.candidates
            if candidate.window_no == window_no
        ]
        self.assertEqual(payload["batches"], expected_batches)
        self.assertEqual(payload["candidates"], expected_candidates)
        self.assertEqual(
            [item["job_id"] for item in payload["decisions_for_jobs_originating_here"]],
            sorted(
                item.job_id
                for item in self.result.decisions
                if item.origin_window_no == window_no
            ),
        )

    def test_latest_run_and_result_round_trip(self) -> None:
        latest = self.store.latest_run_id()
        self.assertEqual(latest, self.result.run_id)
        loaded = self.store.load_run()
        self.assertEqual(loaded["result"], self.result_dict)


if __name__ == "__main__":
    unittest.main()

