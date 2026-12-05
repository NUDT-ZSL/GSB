from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

from _support import workspace  # noqa: E402
from mooring_kernel.database import query_cycle, query_interval  # noqa: E402


class DatabaseTraceTests(unittest.TestCase):
    def test_cycle_trace_matches_pipeline_conclusion(self):
        with workspace() as (root, config, truth, result):
            db_path = root / "output" / config["database"]["filename"]
            self.assertTrue(db_path.is_file())

            trace = query_cycle(db_path, "MOOR-C03", cycle_id="C0078")
            self.assertTrue(trace["found"])
            self.assertTrue(trace["has_degradation"])
            self.assertIn("命中 1 个劣化区间", trace["message"])

            expected_intervals = [
                interval
                for interval in result["intervals"]
                if interval["link_id"] == "MOOR-C03"
                and int(interval["start_cycle_index"]) <= 78 <= int(interval["end_cycle_index"])
            ]
            self.assertEqual(
                [interval["interval_id"] for interval in trace["degradation_intervals"]],
                [interval["interval_id"] for interval in expected_intervals],
            )
            self.assertEqual(trace["degradation_intervals"], expected_intervals)

            expected_windows = [
                window
                for window in result["windows"]
                if window["link_id"] == "MOOR-C03"
                and int(window["start_cycle_index"]) <= 78 <= int(window["end_cycle_index"])
            ]
            self.assertEqual(
                [window["window_id"] for window in trace["windows"]],
                [window["window_id"] for window in expected_windows],
            )
            self.assertEqual(trace["windows"], expected_windows)

            interval_ids = {interval["interval_id"] for interval in expected_intervals}
            expected_actions = [
                action
                for action in result["maintenance"]["actions"]
                if interval_ids.intersection(set(action["merged_interval_ids"]))
            ]
            self.assertEqual(trace["maintenance_actions"], expected_actions)
            self.assertEqual(trace["maintenance_actions"][0]["action_id"], "MA-MOOR-C03")
            self.assertEqual(trace["maintenance_actions"][0]["rank"], 2)

            interval_trace = query_interval(db_path, "DI-C03-W013-W017")
            self.assertTrue(interval_trace["found"])
            self.assertEqual(interval_trace["interval"], expected_intervals[0])
            self.assertEqual(interval_trace["maintenance_action"]["action_id"], "MA-MOOR-C03")

    def test_normal_cycle_explicitly_has_no_degradation_record(self):
        with workspace() as (root, config, truth, result):
            db_path = root / "output" / config["database"]["filename"]
            trace = query_cycle(db_path, "MOOR-A07", cycle_id="C0001")
            self.assertTrue(trace["found"])
            self.assertFalse(trace["has_degradation"])
            self.assertEqual(trace["degradation_intervals"], [])
            self.assertEqual(trace["maintenance_actions"], [])
            self.assertIn("无劣化记录", trace["message"])
            self.assertEqual([window["window_id"] for window in trace["windows"]], ["W-A07-001"])

            missing_cycle_trace = query_cycle(db_path, "MOOR-A07", cycle_index=110)
            self.assertEqual(missing_cycle_trace["cycle"]["pair_state"], "missing_downlink")
            self.assertFalse(missing_cycle_trace["cycle"]["included_in_window_stats"])
            self.assertTrue(missing_cycle_trace["has_degradation"])
            self.assertEqual(
                missing_cycle_trace["degradation_intervals"][0]["interval_id"],
                "DI-A07-W019-W022",
            )
            self.assertEqual(
                missing_cycle_trace["maintenance_actions"][0]["action_id"], "MA-MOOR-A07"
            )

            missing = query_cycle(db_path, "MOOR-NOPE", cycle_id="C0001")
            self.assertFalse(missing["found"])

            connection = sqlite3.connect(db_path)
            try:
                counts = {
                    table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in (
                        "cycle_alignment",
                        "segments",
                        "windows",
                        "window_partitions",
                        "degradation_intervals",
                        "maintenance_actions",
                        "rejection_records",
                    )
                }
            finally:
                connection.close()
            self.assertEqual(counts["cycle_alignment"], 360)
            self.assertEqual(counts["windows"], 69)
            self.assertEqual(counts["degradation_intervals"], 4)
            self.assertEqual(counts["maintenance_actions"], 3)
            self.assertEqual(counts["rejection_records"], 4)
            self.assertGreater(counts["segments"], 30)
            self.assertGreater(counts["window_partitions"], 69)


if __name__ == "__main__":
    unittest.main()
