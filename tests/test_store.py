from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from gsb_correction.generator import build_sample
from gsb_correction.service import CorrectionService


class StoreTests(unittest.TestCase):
    def test_persisted_tables_cover_all_required_artifacts(self) -> None:
        batch, models = build_sample()
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "state.sqlite3"
            with CorrectionService(batch, models, db_path) as service:
                report = service.run()
                persisted = service.persisted_status()
            self.assertEqual(
                persisted["current_pair"],
                {"draft_version": "draft-v3", "target_version": "target-v2"},
            )
            connection = sqlite3.connect(db_path)
            try:
                counts = {}
                for table in (
                    "page_runs",
                    "accept_records",
                    "fallback_segments",
                    "switch_ledger",
                    "batch_progress",
                ):
                    counts[table] = connection.execute(
                        f"SELECT COUNT(*) FROM {table}"
                    ).fetchone()[0]
                self.assertEqual(counts["switch_ledger"], 2)
                self.assertEqual(counts["batch_progress"], 1)
                self.assertGreater(counts["accept_records"], 0)
                self.assertGreater(counts["fallback_segments"], 0)
                row = connection.execute(
                    "SELECT accepted_text FROM page_runs "
                    "WHERE page_order = 1 AND status = 'completed'"
                ).fetchone()
                self.assertEqual(
                    row[0], report["pages"][0]["corrected_text"].replace("\n", "")
                )
            finally:
                connection.close()
            self.assertTrue(report["complete"])
            self.assertTrue(report["truth_check"]["corrected_text_match"])

