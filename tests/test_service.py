from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from gsb_correction.generator import build_sample
from gsb_correction.service import CorrectionService, InjectedFailure


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.batch, self.models = build_sample()

    def _run(self, db_path: Path, fault_after_records: int = 0) -> dict:
        with CorrectionService(self.batch, self.models, db_path) as service:
            return service.run(fault_after_records=fault_after_records)

    def test_full_batch_matches_embedded_truth(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report = self._run(Path(temp_dir) / "state.sqlite3")
        self.assertTrue(report["complete"])
        self.assertTrue(all(value for key, value in report["truth_check"].items() if key != "mismatches"))
        self.assertEqual(
            report["progress"]["processed_pages"],
            [
                {"page_order": 1, "page_id": "vol-1095-A01-p0001"},
                {"page_order": 2, "page_id": "vol-1095-A01-p0002"},
                {"page_order": 3, "page_id": "vol-1095-A01-p0003"},
                {"page_order": 5, "page_id": "vol-1095-A01-p0005"},
                {"page_order": 6, "page_id": "vol-1095-A01-p0006"},
                {"page_order": 7, "page_id": "vol-1095-A01-p0007"},
                {"page_order": 9, "page_id": "vol-1095-A01-p0009"},
                {"page_order": 10, "page_id": "vol-1095-A01-p0010"},
            ],
        )
        self.assertEqual(report["progress"]["unprocessed_pages"], [])

    def test_each_page_stops_at_first_rejection_and_records_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report = self._run(Path(temp_dir) / "state.sqlite3")
        for page in report["pages"]:
            if page["status"] != "completed":
                continue
            self.assertEqual(page["end_reason"], "max_length")
            self.assertEqual(len(page["accept_records"]), page["accepted_count"])
            rejected = [
                record for record in page["accept_records"] if not record["accepted"]
            ]
            self.assertEqual(len(rejected), len(page["truncations"]))
            for record in rejected:
                self.assertEqual(record["basis"], "divergence_exceeds_threshold")
            # Accepted text is canonical target text, including target resampling
            # at every rejected position.
            expected = self.batch["truth"]["pages"][str(page["page_order"])]["corrected_text"]
            self.assertEqual(page["corrected_text"], expected)
            for fallback in page["fallback_segments"]:
                self.assertEqual(fallback["reason"], "first_rejected_position")
                self.assertGreaterEqual(fallback["discarded_count"], 0)

    def test_page_interruption_commits_prefix_and_resumes_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first_service = CorrectionService(self.batch, self.models, root / "resume.sqlite3")
            with self.assertRaises(InjectedFailure):
                first_service.run(fault_after_records=7)
            status = first_service.persisted_status()
            self.assertLess(status["progress"]["last_completed_page_order"], 10)
            self.assertEqual(status["progress"]["in_progress_page"]["page_order"], 1)
            first_service.close()

            resumed = self._run(root / "resume.sqlite3")
            fresh = self._run(root / "fresh.sqlite3")
            self.assertTrue(resumed["complete"])
            self.assertEqual(_canonical(resumed), _canonical(fresh))
            self.assertGreaterEqual(
                status["progress"]["in_progress_page"]["page_order"], 1
            )

    def test_fixed_seed_generator_is_stable(self) -> None:
        batch_again, models_again = build_sample()
        self.assertEqual(_canonical(self.batch), _canonical(batch_again))
        self.assertEqual(_canonical(self.models), _canonical(models_again))

    def test_low_confidence_entries_report_position_and_divergence(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report = self._run(Path(temp_dir) / "state.sqlite3")
        self.assertGreater(len(report["low_confidence_pages"]), 0)
        for page in report["low_confidence_pages"]:
            self.assertTrue(page["positions"])
            for position in page["positions"]:
                self.assertGreaterEqual(
                    position["divergence"], report["low_confidence_threshold"]
                )
                self.assertEqual(position["metric"], "total_variation")

