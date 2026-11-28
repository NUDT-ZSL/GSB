"""标准库 unittest 验收测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from weather_repair.conflict import winner_rule_key
from weather_repair.constants import (
    ERROR_COMPONENT_REGRESSION,
    ERROR_DUPLICATE_STATION_ID,
    ERROR_PARENT_VERSION_NOT_FOUND,
    PHASE_DIAGNOSE,
    PHASE_READ_REPAIR,
)
from weather_repair.db import Database
from weather_repair.generator import build_fixture, write_fixture
from weather_repair.ingest import ingest_fixtures
from weather_repair.runner import run_demo
from weather_repair.vector import VersionVector, compare_versions


class VectorTests(unittest.TestCase):
    def test_componentwise_dominance_and_concurrency_ignore_time(self) -> None:
        left = VersionVector({"R-A": 2, "R-B": 1})
        right = VersionVector({"R-A": 1, "R-B": 1})
        relation = compare_versions(left, right)
        self.assertEqual(relation.relation, "dominates")
        self.assertEqual(relation.left_greater[0].replica_id, "R-A")
        self.assertEqual(relation.left_greater[0].delta, 1)

        concurrent = compare_versions({"R-A": 2}, {"R-B": 2})
        self.assertEqual(concurrent.relation, "concurrent")
        self.assertEqual(
            {item.replica_id for item in concurrent.left_greater}, {"R-A"}
        )
        self.assertEqual(
            {item.replica_id for item in concurrent.right_greater}, {"R-B"}
        )
        self.assertEqual(compare_versions({"R-A": 1}, {"R-A": 1}).relation, "equal")

    def test_conflict_winner_uses_time_then_priority(self) -> None:
        versions = {
            "early": {"observed_at": "2026-11-29T01:00:00Z"},
            "late": {"observed_at": "2026-11-29T02:00:00Z"},
            "same-a": {"observed_at": "2026-11-29T02:00:00Z"},
        }
        early = {
            "version_id": "early",
            "priority": 99,
            "vector": {"R-A": 1},
        }
        late = {"version_id": "late", "priority": 1, "vector": {"R-B": 1}}
        self.assertGreater(
            winner_rule_key(late, versions), winner_rule_key(early, versions)
        )
        higher = {
            "version_id": "same-a",
            "priority": 20,
            "vector": {"R-A": 1, "R-B": 1},
        }
        lower = {
            "version_id": "late",
            "priority": 5,
            "vector": {"R-B": 1},
        }
        self.assertGreater(
            winner_rule_key(higher, versions), winner_rule_key(lower, versions)
        )


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.report = run_demo(
            db_path=cls.root / "weather.db",
            fixture_dir=cls.root / "fixtures",
            artifact_dir=cls.root / "reports",
            reset=True,
        )
        cls.db = Database(cls.root / "weather.db")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db.close()
        cls.tmp.cleanup()

    def test_business_errors_are_recorded_and_invalid_versions_isolated(self) -> None:
        codes = {
            row["error_code"] for row in self.db.query("SELECT * FROM rejected_versions")
        }
        self.assertIn(ERROR_PARENT_VERSION_NOT_FOUND, codes)
        self.assertIn(ERROR_COMPONENT_REGRESSION, codes)
        self.assertIn(ERROR_DUPLICATE_STATION_ID, codes)
        for version_id in (
            "V-INVALID-PARENT-01",
            "V-INVALID-REGRESSION-01",
        ):
            row = self.db.query_one(
                "SELECT COUNT(*) AS c FROM versions WHERE version_id=?", (version_id,)
            )
            self.assertEqual(int(row["c"]), 0)
            row = self.db.query_one(
                "SELECT COUNT(*) AS c FROM comparison_results "
                "WHERE left_version_id=? OR right_version_id=?",
                (version_id, version_id),
            )
            self.assertEqual(int(row["c"]), 0)

    def test_relation_support_and_dag(self) -> None:
        comparisons = self.report["comparisons"]
        self.assertGreater(comparisons["comparison_count"], 0)
        relations = {record["relation"] for record in comparisons["records"][0]["comparisons"]}
        self.assertTrue(relations)
        concurrent = [
            item
            for record in comparisons["records"]
            for item in record["comparisons"]
            if item["relation"] == "concurrent"
        ]
        self.assertTrue(concurrent)
        self.assertTrue(
            all(
                item["support"]["left_greater_components"]
                and item["support"]["right_greater_components"]
                for item in concurrent
            )
        )
        edge = self.db.query_one("SELECT COUNT(*) AS c FROM version_edges")
        self.assertGreater(int(edge["c"]), 0)

    def test_read_lists_are_mutually_exclusive_and_cover_online(self) -> None:
        report = self.report["read_diagnostics"]
        self.assertTrue(report["coverage_ok"])
        self.assertTrue(report["mutually_exclusive"])
        for record in report["lists"]:
            online = set(record["online_replicas"])
            lagging = {item["replica_id"] for item in record["lagging"]}
            concurrent = {item["replica_id"] for item in record["concurrent"]}
            latest = {item["replica_id"] for item in record["latest"]}
            self.assertFalse(lagging & concurrent)
            self.assertEqual(lagging | concurrent | latest, online)
            self.assertNotIn("R-C", online)
            self.assertIn("R-C", {item["replica_id"] for item in record["unreadable"]})

    def test_repair_conflict_writeback_and_consistency(self) -> None:
        repair = self.report["read_repair"]
        self.assertEqual(repair["repair_count"], 7)
        for entry in repair["entries"]:
            self.assertTrue(entry["session_id"])
            self.assertEqual(entry["status"], "applied")
            self.assertNotEqual(entry["before_vector"], entry["after_vector"])
        conflicts = self.report["conflict_resolution"]
        self.assertEqual(conflicts["conflict_count"], 5)
        for conflict in conflicts["entries"]:
            self.assertTrue(conflict["suppressed_branches"])
            winner_version = self.db.query_one(
                "SELECT writer_replica FROM versions WHERE version_id=?",
                (conflict["winner_version_id"],),
            )
            self.assertEqual(conflict["winner_replica"], winner_version["writer_replica"])
            for candidate in conflict["candidates"]:
                row = self.db.query_one(
                    "SELECT writer_replica FROM versions WHERE version_id=?",
                    (candidate["version_id"],),
                )
                self.assertEqual(candidate["replica_id"], row["writer_replica"])
            for branch in conflict["suppressed_branches"]:
                self.assertTrue(branch["value"])
                self.assertIn("parent_vector", branch)
                self.assertIn("replica_id", branch)
                row = self.db.query_one(
                    "SELECT writer_replica FROM versions WHERE version_id=?",
                    (branch["branch_version_id"],),
                )
                self.assertEqual(branch["replica_id"], row["writer_replica"])
        self.assertEqual(self.report["summary"]["conflict_replica_writebacks"], 10)
        self.assertTrue(self.report["consistency_before_recovery"]["all_consistent"])
        self.assertTrue(self.report["consistency_final"]["all_consistent"])
        self.assertEqual(
            self.report["read_value_comparison"]["changed_replica_count"], 12
        )

    def test_recovery_is_incremental_and_matches_full(self) -> None:
        verification = self.report["incremental_verification"]
        self.assertEqual(verification["affected_record_count"], 6)
        self.assertTrue(verification["all_equal"])
        self.assertGreater(self.report["recovery_comparisons"]["comparison_count"], 0)
        self.assertTrue(self.report["unaffected_state_check"]["unchanged"])
        self.assertTrue(self.report["unaffected_state_check"]["history_unchanged"])
        conflict_records = [
            item
            for item in verification["records"]
            if item["incremental_conflict"] is not None
        ]
        self.assertTrue(conflict_records)
        for item in conflict_records:
            self.assertEqual(item["incremental_conflict"], item["full_conflict"])
        recovery = self.report["recovery_read_value_comparison"]
        self.assertEqual(recovery["session_count"], 6)
        for session in recovery["sessions"]:
            self.assertIn("R-C", {item["replica_id"] for item in session["replicas"]})

    def test_repeat_run_is_idempotent(self) -> None:
        second = run_demo(
            db_path=self.root / "weather.db",
            fixture_dir=self.root / "fixtures",
            artifact_dir=self.root / "reports",
        )
        self.assertTrue(second["all_phases_complete"])
        self.assertEqual(
            second["summary"]["total_actions"],
            self.report["summary"]["total_actions"],
        )
        self.assertEqual(
            second["summary"]["applied_actions"],
            self.report["summary"]["applied_actions"],
        )


class ResumeTests(unittest.TestCase):
    def test_tiny_budget_reaches_same_terminal_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = run_demo(
                db_path=root / "baseline.db",
                fixture_dir=root / "fixtures",
                artifact_dir=root / "baseline-reports",
                reset=True,
            )
            runs = 0
            paused_seen = False
            while True:
                report = run_demo(
                    db_path=root / "resume.db",
                    fixture_dir=root / "fixtures",
                    artifact_dir=root / "resume-reports",
                    max_action_writes=1,
                )
                runs += 1
                if not report["all_phases_complete"]:
                    paused_seen = True
                if report["all_phases_complete"]:
                    break
                self.assertLess(runs, 100)
            self.assertTrue(paused_seen)
            self.assertEqual(
                report["summary"]["total_actions"],
                baseline["summary"]["total_actions"],
            )
            self.assertEqual(
                report["summary"]["applied_actions"],
                baseline["summary"]["total_actions"],
            )
            self.assertEqual(
                report["incremental_verification"]["all_equal"],
                baseline["incremental_verification"]["all_equal"],
            )
            self.assertEqual(
                report["consistency_final"]["all_consistent"],
                baseline["consistency_final"]["all_consistent"],
            )


class ParentVectorInferenceTests(unittest.TestCase):
    def test_missing_parent_id_can_be_resolved_from_unique_parent_vector(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = build_fixture(9)
            target = next(
                entry["version"]
                for entry in fixture["replica_logs"]
                if entry["version"]["version_id"] == "V-ST-N01-0100-B2"
            )
            target["parent_version_id"] = None
            write_fixture(fixture, root / "fixtures")
            db = Database(root / "weather.db")
            try:
                ingest_fixtures(db, root / "fixtures")
                row = db.query_one(
                    "SELECT parent_version_id FROM versions "
                    "WHERE version_id='V-ST-N01-0100-B2'"
                )
                self.assertEqual(row["parent_version_id"], "V-ST-N01-0100-A1")
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
