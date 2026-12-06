from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from manuscript_room.generator import generate_dataset
from manuscript_room.pipeline import execute_pipeline
from manuscript_room.report import render_human_report, write_json_report


class PipelineTests(unittest.TestCase):
    def test_end_to_end_acceptance_and_json_report(self) -> None:
        payload = generate_dataset(seed=20261207)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            db_path = root / "room.sqlite3"
            report = execute_pipeline(
                payload, database_path=db_path, reset_database=True
            )
            self.assertTrue(report["acceptance"]["passed"])
            self.assertEqual(len(report["sessions"]), 2)
            self.assertEqual(report["loading"]["error_count"], 7)
            self.assertTrue(
                report["incremental"]["full_recompute_comparison"][
                    "consistent"
                ]
            )
            self.assertEqual(
                report["incremental"]["dependency"][
                    "unaffected_verification"
                ]["checked_count"],
                3,
            )
            self.assertTrue(
                report["database"]["version_change_detected"]
            )
            self.assertTrue(
                report["database"]["old_version_preserved"]
            )
            self.assertEqual(
                report["database"]["stats"]["snapshot_count"], 3
            )
            advice = report["batch_advice"][0]
            self.assertIn("decay_drop", advice)
            self.assertIn("new_topic_rise", advice)
            self.assertTrue(advice["decay_drop"])
            self.assertTrue(advice["new_topic_rise"])
            self.assertTrue(advice["similarity_change"])

            output = root / "report.json"
            written = write_json_report(report, output)
            decoded = json.loads(written.read_text(encoding="utf-8"))
            self.assertEqual(decoded["schema_version"], "1.0")
            self.assertIn(
                "手稿整理室确定性兴趣与排序报告",
                render_human_report(report),
            )
            self.assertGreater(db_path.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
