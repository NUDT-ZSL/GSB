from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from order_index.builder import SimulatedCrash
from order_index.config import load_configuration
from order_index.pipeline import OnlineIndexPipeline


ROOT = Path(__file__).resolve().parents[1]
DEFINITIONS = ROOT / "config" / "index_definitions.json"


class PipelineTests(unittest.TestCase):
    def _run_full(self, workdir: Path) -> dict:
        pipeline = OnlineIndexPipeline(workdir, DEFINITIONS)
        pipeline.prepare()
        return pipeline.run()

    def _run_crashing(self, workdir: Path, **crash: int | None) -> None:
        pipeline = OnlineIndexPipeline(workdir, DEFINITIONS, **crash)
        pipeline.prepare()
        with self.assertRaises(SimulatedCrash):
            pipeline.run()

    def _resume(self, workdir: Path) -> dict:
        pipeline = OnlineIndexPipeline(workdir, DEFINITIONS)
        pipeline.ensure_prepared()
        return pipeline.run()

    def test_full_build_is_consistent_and_repeatable(self) -> None:
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            first = self._run_full(Path(first_dir) / "runtime")
            second = self._run_full(Path(second_dir) / "runtime")
            self.assertEqual(first, second, "same seed must produce an identical report")

            checks = first["final_checks"]
            self.assertTrue(checks["all_checks_passed"])
            self.assertTrue(checks["baseline_match"])
            self.assertTrue(checks["no_missing_entries"])
            self.assertTrue(checks["no_stale_entries"])
            self.assertTrue(checks["unique_constraints_ok"])
            self.assertTrue(checks["replay_commit_order_ok"])
            self.assertTrue(checks["switch_not_half_visible"])
            self.assertEqual(first["snapshot_scan"]["initial_entries_total"], 420)
            self.assertEqual(first["snapshot_scan"]["captured_changes_during_scan"], 8)

    def test_query_visibility_switches_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = self._run_full(Path(directory) / "runtime")
            for phase in ("before_queries", "during_queries"):
                for query in report[phase]:
                    self.assertEqual(query["path"], "base_table")
                    self.assertFalse(query["hit_index"])
            for query in report["after_queries"]:
                self.assertEqual(query["path"], "online_index")
                self.assertTrue(query["hit_index"])
                self.assertIn(query["lookup_index"], " ".join(query["plan"]))
            for query in report["switch"]["switch_pre_queries"]:
                self.assertEqual(query["path"], "base_table")
            for query in report["switch"]["switch_post_queries"]:
                self.assertEqual(query["path"], "online_index")
                self.assertTrue(query["hit_index"])

    def test_switch_blocks_writes_and_arbitrates_duplicate_by_commit_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workdir = Path(directory) / "runtime"
            report = self._run_full(workdir)
            switch = report["switch"]
            self.assertEqual(len(switch["blocked_events"]), 2)
            self.assertTrue(
                all(event["blocked_during_switch"] for event in switch["blocked_events"])
            )
            results = {item["event_id"]: item for item in switch["resumed_results"]}
            self.assertEqual(results[301]["status"], "accepted")
            self.assertEqual(results[302]["status"], "rejected")
            self.assertEqual(results[302]["winner_row_id"], 9701)
            self.assertEqual(results[302]["rejected_row_id"], 9702)
            self.assertLess(results[301]["txn_seq"], results[302]["txn_seq"])

            connection = sqlite3.connect(workdir / "orders.db")
            try:
                items = [
                    tuple(row)
                    for row in connection.execute(
                        "SELECT item_id, dish_code FROM order_items "
                        "WHERE order_id = 50 ORDER BY item_id"
                    )
                ]
                unique_key_rows = [
                    tuple(row)
                    for row in connection.execute(
                        "SELECT row_id, k0, k1 FROM _oidx_items_order_dish_unique "
                        "WHERE k0 = 50 ORDER BY row_id"
                    )
                ]
                duplicate_base_count = connection.execute(
                    """
                    SELECT COUNT(*) FROM (
                        SELECT order_id, dish_code COLLATE NOCASE
                        FROM order_items
                        GROUP BY order_id, dish_code COLLATE NOCASE
                        HAVING COUNT(*) > 1
                    )
                    """
                ).fetchone()[0]
            finally:
                connection.close()

            self.assertEqual(items, [(148, "D004"), (149, "D006")])
            self.assertEqual(unique_key_rows, [(148, 50, "D004"), (149, 50, "D006")])
            self.assertEqual(duplicate_base_count, 0)

    def test_replay_respects_delete_then_key_change_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            report = self._run_full(Path(directory) / "runtime")
            rejections = report["replay"]["admission_rejections"]
            self.assertEqual(len(rejections), 1)
            rejection = rejections[0]
            self.assertEqual(rejection["event_id"], 212)
            self.assertEqual(rejection["winner_row_id"], 149)
            self.assertEqual(rejection["rejected_row_id"], 9800)
            self.assertEqual(rejection["key"], [50, "d006"])
            self.assertEqual(report["verification"]["before_repair"]["missing_total"], 1)
            self.assertEqual(report["verification"]["before_repair"]["stale_total"], 1)
            self.assertEqual(
                report["verification"]["repair"]["rebuilt_partitions"],
                {"orders_store_date": [0, 6]},
            )

    def test_scan_checkpoint_resume_has_no_duplicates_or_gaps(self) -> None:
        with tempfile.TemporaryDirectory() as complete_dir, tempfile.TemporaryDirectory() as crash_dir:
            complete = self._run_full(Path(complete_dir) / "runtime")
            crashing_workdir = Path(crash_dir) / "runtime"
            self._run_crashing(
                crashing_workdir,
                crash_after_scan_chunks=4,
                crash_after_replay_batches=None,
            )
            resumed = self._resume(crashing_workdir)
            self.assertTrue(resumed["recovery"]["resumed"])
            self.assertEqual(resumed["recovery"]["started_stage"], "SCANNING")
            complete_copy = dict(complete)
            resumed_copy = dict(resumed)
            complete_copy.pop("recovery")
            resumed_copy.pop("recovery")
            self.assertEqual(complete_copy, resumed_copy)

    def test_replay_checkpoint_resume_has_no_duplicates_or_gaps(self) -> None:
        with tempfile.TemporaryDirectory() as complete_dir, tempfile.TemporaryDirectory() as crash_dir:
            complete = self._run_full(Path(complete_dir) / "runtime")
            crashing_workdir = Path(crash_dir) / "runtime"
            self._run_crashing(
                crashing_workdir,
                crash_after_scan_chunks=None,
                crash_after_replay_batches=2,
            )
            resumed = self._resume(crashing_workdir)
            self.assertTrue(resumed["recovery"]["resumed"])
            self.assertEqual(resumed["recovery"]["started_stage"], "REPLAYING")
            complete_copy = dict(complete)
            resumed_copy = dict(resumed)
            complete_copy.pop("recovery")
            resumed_copy.pop("recovery")
            self.assertEqual(complete_copy, resumed_copy)

    def test_configuration_loads_collations_and_unique_rule(self) -> None:
        configuration = load_configuration(DEFINITIONS)
        unique = configuration.index_by_id("items_order_dish_unique")
        self.assertTrue(unique.unique)
        self.assertEqual(unique.key_columns[1].collation, "NOCASE")
        item_lookup = configuration.index_by_id("items_dish_code")
        self.assertFalse(item_lookup.unique)


if __name__ == "__main__":
    unittest.main()
