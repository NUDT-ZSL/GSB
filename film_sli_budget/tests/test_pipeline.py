from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from film_sli.allocation import build_allocation
from film_sli.checks import run_boundary_checks, verify_ground_truth
from film_sli.generator import build_main_dataset
from film_sli.analysis import analyze_dataset
from film_sli.reconcile import reconcile_dataset, run_incremental_analysis
from film_sli.storage import AuditStore
from film_sli.validation import load_events


class ValidationTests(unittest.TestCase):
    def test_invalid_batch_codes_are_rejected_with_batch_id(self) -> None:
        dataset = {
            "config": {},
            "batch_events": [
                {"batch_id": "B-NEG", "total_frames": -1, "success_frames": 0,
                 "failed_frames": 0, "logical_start": 0},
                {"batch_id": "B-SUM", "total_frames": 10, "success_frames": 8,
                 "failed_frames": 1, "logical_start": 0},
                {"batch_id": "B-OK", "total_frames": 2, "success_frames": 2,
                 "failed_frames": 0, "logical_start": 0},
                {"event_id": "PH-BAD", "action": "pause", "logical_time": 0,
                 "phase_id": "P1"},
                {"event_id": "PH-OK", "action": "rollback", "logical_time": 1,
                 "phase_id": "P1"},
            ],
            "phase_events": [
                {"event_id": "PH-BAD", "action": "pause", "logical_time": 0,
                 "phase_id": "P1"},
                {"event_id": "PH-OK", "action": "rollback", "logical_time": 1,
                 "phase_id": "P1"},
            ],
        }
        loaded = load_events(dataset)
        codes = {issue.business_code for issue in loaded.issues}
        self.assertIn("BATCH_FRAME_COUNT_INVALID", codes)
        self.assertIn("BATCH_FRAME_SUM_MISMATCH", codes)
        self.assertIn("PHASE_ACTION_INVALID", codes)
        self.assertEqual([batch["batch_id"] for batch in loaded.batches], ["B-OK"])
        self.assertEqual([event["event_id"] for event in loaded.phase_events], ["PH-OK"])
        mismatch = next(issue for issue in loaded.issues if issue.business_code == "BATCH_FRAME_SUM_MISMATCH")
        self.assertEqual(mismatch.batch_id, "B-SUM")


class AllocationTests(unittest.TestCase):
    def test_higher_history_rate_gets_more_budget_and_conserves(self) -> None:
        history_batches = [
            {"batch_id": "H-LOW", "frame_type": "low", "frame_type_label": "低",
             "total_frames": 1000, "success_frames": 990, "failed_frames": 10},
            {"batch_id": "H-MID", "frame_type": "mid", "frame_type_label": "中",
             "total_frames": 1000, "success_frames": 950, "failed_frames": 50},
            {"batch_id": "H-HIGH", "frame_type": "high", "frame_type_label": "高",
             "total_frames": 1000, "success_frames": 800, "failed_frames": 200},
        ]
        future = [
            {"batch_id": "F-LOW", "frame_type": "low", "remaining_unlaunched_frames": 100},
            {"batch_id": "F-MID", "frame_type": "mid", "remaining_unlaunched_frames": 100},
            {"batch_id": "F-HIGH", "frame_type": "high", "remaining_unlaunched_frames": 100},
        ]
        plan = build_allocation(future, history_batches, consumed_budget=0, quota=100)
        allocated = {row["frame_type"]: row["allocated_budget_frames"] for row in plan["rows"]}
        self.assertEqual(sum(allocated.values()), 100)
        self.assertTrue(plan["conservation_ok"])
        self.assertLess(allocated["low"], allocated["mid"])
        self.assertLess(allocated["mid"], allocated["high"])
        self.assertTrue(plan["type_rate_monotonic_ok"])


class MainScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dataset = build_main_dataset()
        cls.result = analyze_dataset(cls.dataset, run_id="TEST-MAIN")
        cls.reconciliation = reconcile_dataset(cls.dataset)

    def test_ground_truth_and_boundary_checks_pass(self) -> None:
        truth = verify_ground_truth(self.dataset, self.result)
        self.assertTrue(truth["passed"], truth)
        checks = run_boundary_checks()
        self.assertTrue(all(check["passed"] for check in checks), checks)

    def test_duplicate_is_idempotent_and_current_version_wins(self) -> None:
        dup = [batch for batch in self.result["batches"] if batch["batch_id"] == "B-DUP-018"]
        self.assertEqual(len(dup), 1)
        self.assertEqual(dup[0]["record_version"], 2)
        self.assertEqual(dup[0]["failed_frames"], 5)
        incremental = run_incremental_analysis(self.dataset)
        self.assertEqual(incremental["replacement_count"], 1)
        dup_window = [
            item for item in incremental["contributions"]
            if item["batch_id"] == "B-DUP-018"
        ]
        self.assertEqual(sum(item["attributed_failed_frames"] for item in dup_window), 5)

    def test_reconciliation_has_no_material_difference(self) -> None:
        self.assertTrue(self.reconciliation["passed"], self.reconciliation["diffs"])
        self.assertEqual(self.reconciliation["material_diff_count"], 0)

    def test_budget_and_allocation_conservation(self) -> None:
        self.assertTrue(self.result["budget_summary"]["invariant_ok"])
        self.assertLessEqual(
            self.result["budget_summary"]["total_consumed"],
            self.result["config"]["quota_failed_frames"],
        )
        allocation = self.result["allocation"]
        self.assertTrue(allocation["conservation_ok"])
        self.assertEqual(
            allocation["consumed_budget"] + allocation["allocated_total"],
            allocation["quota_failed_frames"],
        )
        type_totals = {
            item["frame_type"]: item["allocated_budget_frames"]
            for item in allocation["type_summary"]
        }
        self.assertEqual(
            [type_totals["clean_archive"], type_totals["aged_35mm"],
             type_totals["grain_heavy"], type_totals["flicker_severe"]],
            sorted([type_totals["clean_archive"], type_totals["aged_35mm"],
                    type_totals["grain_heavy"], type_totals["flicker_severe"]]),
        )

    def test_rollback_decision_points_to_worst_batch(self) -> None:
        rollback = next(
            decision for decision in self.result["phase_decisions"]
            if decision["verdict"] == "ROLLBACK"
        )
        self.assertEqual(rollback["phase_id"], "P2_GRAY")
        self.assertEqual(rollback["rollback_event_id"], "PH-004")
        self.assertEqual(rollback["max_consumed_batch_id"], "B-FLICKER-009")
        self.assertEqual(rollback["max_consumed_frame_type"], "flicker_severe")
        self.assertEqual(rollback["max_consumed_frames"], 48)

    def test_sqlite_persists_and_queries_rollback_top_batch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "audit.sqlite3"
            with AuditStore(db_path) as store:
                store.persist_analysis(self.result, reconciliation=self.reconciliation)
                rows = store.rollback_top_batches("TEST-MAIN")
            self.assertGreaterEqual(len(rows), 4)
            top = rows[0]
            self.assertEqual(top["batch_id"], "B-FLICKER-009")
            self.assertEqual(top["frame_type"], "flicker_severe")
            self.assertEqual(top["consumed_failure_frames"], 48)


if __name__ == "__main__":
    unittest.main()
