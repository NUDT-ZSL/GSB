from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from gsb_correction.generator import build_sample
from gsb_correction.service import CorrectionService


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class SwitchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.batch, self.models = build_sample()

    def _run(self, batch: dict, db_path: Path) -> dict:
        with CorrectionService(batch, self.models, db_path) as service:
            return service.run()

    def test_default_switches_are_page_fenced_and_unmixed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report = self._run(self.batch, Path(temp_dir) / "state.sqlite3")
        self.assertTrue(report["page_sequence_check"]["page_order_contiguous"])
        self.assertTrue(report["page_sequence_check"]["no_cross_version_mixing"])
        for ledger in report["switch_ledger"]:
            self.assertEqual(ledger["status"], "applied")
            self.assertTrue(ledger["sequence_contiguous"])
            self.assertFalse(ledger["cross_version_mixed"])
            self.assertEqual(ledger["inflight_disposition"], "retain_completed_page")
        self.assertEqual(
            [
                (
                    item["from_page_order"],
                    item["to_page_order"],
                    item["draft_version"],
                    item["target_version"],
                )
                for item in report["version_segments"]
            ],
            [
                (1, 3, "draft-v1", "target-v1"),
                (4, 6, "draft-v2", "target-v2"),
                (7, 10, "draft-v3", "target-v2"),
            ],
        )
        self.assertEqual(
            [(page["page_order"], page["attempt"]) for page in report["pages"][:3]],
            [(1, 1), (2, 1), (3, 1)],
        )

    def test_rework_disposition_reprocesses_boundary_page_on_new_pair(self) -> None:
        batch = copy.deepcopy(self.batch)
        batch["switch_events"][0]["inflight_disposition"] = "rework"
        with tempfile.TemporaryDirectory() as temp_dir:
            report = self._run(batch, Path(temp_dir) / "state.sqlite3")
        first_switch = report["switch_ledger"][0]
        self.assertEqual(first_switch["inflight_disposition"], "rework")
        page_three = report["pages"][2]
        self.assertEqual(page_three["attempt"], 2)
        self.assertEqual(page_three["draft_version"], "draft-v2")
        self.assertEqual(page_three["target_version"], "target-v2")
        self.assertEqual(
            report["version_segments"][0]["to_page_order"],
            2,
        )
        self.assertEqual(report["version_segments"][1]["from_page_order"], 3)
        self.assertTrue(report["page_sequence_check"]["no_cross_version_mixing"])
        self.assertTrue(report["truth_check"]["corrected_text_match"])

    def test_over_budget_switch_is_rejected_with_reason(self) -> None:
        batch = copy.deepcopy(self.batch)
        batch["switch_events"][1]["target_version"] = "target-v3"
        with tempfile.TemporaryDirectory() as temp_dir:
            report = self._run(batch, Path(temp_dir) / "state.sqlite3")
        second_switch = report["switch_ledger"][1]
        self.assertEqual(second_switch["status"], "rejected")
        self.assertIn("over budget", second_switch["rejection_reason"])
        self.assertEqual(report["progress"]["current_draft_version"], "draft-v2")
        self.assertEqual(report["progress"]["current_target_version"], "target-v2")
        self.assertTrue(report["page_sequence_check"]["no_cross_version_mixing"])

    def test_retried_run_is_identical(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "state.sqlite3"
            first = self._run(self.batch, db_path)
            second = self._run(self.batch, db_path)
        self.assertEqual(_canonical(first), _canonical(second))

