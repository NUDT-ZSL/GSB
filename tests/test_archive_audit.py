import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from archive_audit import cli, coverage_checker, kernel


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


def load_sample_analysis():
    batches = kernel.normalize_batches(kernel.load_json(SAMPLES / "batches.json"))
    replicas = kernel.normalize_replicas(kernel.load_json(SAMPLES / "replicas.json"))
    tasks = kernel.normalize_tasks(kernel.load_json(SAMPLES / "tasks.json"))
    events = kernel.normalize_events(kernel.load_json(SAMPLES / "events.json"))
    return kernel.analyze(batches, replicas, tasks, events)


class SampleAdjudicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.analysis = load_sample_analysis()
        cls.results = cls.analysis["batch_results"]

    def test_owner_coverage_and_defect(self):
        b001 = self.results["B-001"]
        self.assertEqual(b001["owner"]["owner_cluster_id"], "C-EAST")
        self.assertEqual(b001["owner"]["ownership_basis"], kernel.OWNER_SINGLE_FULL)
        east = next(m for m in b001["cluster_coverage"] if m["cluster_id"] == "C-EAST")
        self.assertEqual((east["covered_page_count"], east["declared_page_count"]), (12, 12))
        self.assertTrue(east["is_full"])

        b004 = self.results["B-004"]
        self.assertEqual(b004["owner"]["owner_cluster_id"], "C-ALPHA")
        self.assertEqual(b004["owner"]["ownership_basis"], kernel.OWNER_CROSS_ASSEMBLY)
        self.assertEqual(b004["owner"]["ranked_clusters"][0]["cluster_id"], "C-ALPHA")

        b005 = self.results["B-005"]
        self.assertTrue(b005["data_defect"])
        self.assertTrue(any("UNKNOWN_PAGE_NUMBERS" in reason for reason in b005["defect_reasons"]))
        delta = next(m for m in b005["cluster_coverage"] if m["cluster_id"] == "C-DELTA")
        self.assertEqual(delta["covered_page_count"], 5)
        self.assertEqual(delta["extra_pages"], [7])

    def test_scheduling_verdicts_and_stable_order(self):
        b001_tasks = self.results["B-001"]["task_findings"]
        self.assertEqual(b001_tasks[0]["verdict"], kernel.VERDICT_CONTINUE)
        self.assertEqual(b001_tasks[0]["conflict_flags"], [])

        b002_task = self.results["B-002"]["task_findings"][0]
        self.assertEqual(b002_task["task_id"], "T-B002-WEST-ERR")
        self.assertEqual(b002_task["verdict"], kernel.VERDICT_PAUSE)
        self.assertIn("owner_cluster_mismatch", b002_task["conflict_flags"])
        self.assertIn("execution_cluster_not_full", b002_task["conflict_flags"])

        b004_tasks = self.results["B-004"]["task_findings"]
        self.assertEqual([task["task_id"] for task in b004_tasks], ["T-B004-01", "T-B004-02"])
        self.assertTrue(all(task["verdict"] == kernel.VERDICT_REDISPATCH for task in b004_tasks))
        self.assertIn("owner_cluster_mismatch", b004_tasks[1]["conflict_flags"])

        b005_task = self.results["B-005"]["task_findings"][0]
        self.assertEqual(b005_task["verdict"], kernel.VERDICT_PAUSE)
        self.assertIn("manifest_data_defect", b005_task["conflict_flags"])

    def test_fault_recommendations_and_healthy_exclusion(self):
        b002 = self.results["B-002"]
        self.assertTrue(b002["fault_impact"]["affected"])
        self.assertEqual(b002["recommendation"]["action"], kernel.ACTION_ROLLBACK)
        self.assertEqual(b002["recommendation"]["target_cluster_id"], "C-EAST")
        self.assertEqual(b002["recommendation"]["gap_pages"], [])
        self.assertIn("EVT-20261206-NODE-W1-FAIL", b002["recommendation"]["trigger_event_ids"])

        b003 = self.results["B-003"]
        self.assertEqual(b003["owner"]["owner_cluster_id"], "C-WEST")
        self.assertEqual(b003["recommendation"]["action"], kernel.ACTION_MIGRATE)
        self.assertEqual(b003["recommendation"]["target_cluster_id"], "C-SOUTH")
        self.assertEqual(b003["recommendation"]["gap_pages"], [1, 2, 3])

        affected = {
            bid for bid, result in self.results.items()
            if result["fault_impact"]["affected"]
        }
        self.assertEqual(affected, {"B-002", "B-003"})
        for healthy_id in ("B-001", "B-004", "B-005", "B-006"):
            self.assertIsNone(self.results[healthy_id]["recommendation"])


class StorageResumeAndCheckerTests(unittest.TestCase):
    def test_node_fault_scope_is_node_level(self):
        events = kernel.normalize_events(
            [
                {
                    "event_id": "EVT-NODE-1",
                    "event_type": "node_failure",
                    "node_id": "N-FAILED",
                    "cluster_id": "C-CLUSTER",
                    "status": "active",
                    "occurred_at": "2026-12-06T09:00:00+08:00",
                }
            ]
        )
        replicas = kernel.normalize_replicas(
            [
                {"batch_id": "B-SCOPE", "cluster_id": "C-CLUSTER", "node_id": "N-FAILED", "pages": [1, 2]},
                {"batch_id": "B-SCOPE", "cluster_id": "C-CLUSTER", "node_id": "N-HEALTHY", "pages": [1, 2, 3, 4]},
            ]
        )
        fault = kernel.build_fault_state(events, replicas)
        self.assertEqual(fault["cluster_wide_down"], {})
        self.assertEqual(fault["offline_nodes"], {"N-FAILED": "EVT-NODE-1"})
        available = kernel.available_replicas(replicas, fault)
        self.assertEqual([record["node_id"] for record in available], ["N-HEALTHY"])

        batch = {
            "batch_id": "B-SCOPE",
            "title": "scope",
            "declared_page_count": 4,
            "expected_pages": [1, 2, 3, 4],
            "change_event_id": None,
            "source_index": 0,
        }
        analysis = kernel.analyze([batch], replicas, [], events)
        result = analysis["batch_results"]["B-SCOPE"]
        effective_c1 = next(
            metric for metric in result["effective_cluster_coverage"] if metric["cluster_id"] == "C-CLUSTER"
        )
        self.assertEqual(effective_c1["covered_page_count"], 4)
        self.assertTrue(effective_c1["is_full"])

    def test_crash_resume_and_independent_checker(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "audit.db"
            base_args = [
                "run",
                "--batches", str(SAMPLES / "batches.json"),
                "--replicas", str(SAMPLES / "replicas.json"),
                "--tasks", str(SAMPLES / "tasks.json"),
                "--events", str(SAMPLES / "events.json"),
                "--db", str(db_path),
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                interrupted_code = cli.main(base_args + ["--crash-after", "2"])
            self.assertEqual(interrupted_code, 2)

            raw = sqlite3.connect(db_path)
            self.assertEqual(raw.execute("SELECT COUNT(*) FROM batch_commits").fetchone()[0], 2)
            run_row = raw.execute("SELECT run_id, status FROM runs").fetchone()
            self.assertEqual(run_row[1], "running")
            run_id = run_row[0]
            raw.close()

            with contextlib.redirect_stdout(io.StringIO()):
                completed_code = cli.main(base_args)
            self.assertEqual(completed_code, 0)

            raw = sqlite3.connect(db_path)
            self.assertEqual(raw.execute("SELECT COUNT(*) FROM batch_commits WHERE run_id=?", (run_id,)).fetchone()[0], 6)
            self.assertEqual(raw.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()[0], "completed")
            self.assertEqual(raw.execute("SELECT COUNT(*) FROM change_history").fetchone()[0], 6)
            raw.close()

            report = coverage_checker.run_check(
                SAMPLES / "batches.json",
                SAMPLES / "replicas.json",
                db_path,
                write_db=True,
            )
            self.assertTrue(report["consistent"], msg=json.dumps(report, ensure_ascii=False))
            self.assertEqual(report["difference_count"], 0)

    def test_run_reconciles_removed_batch(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            db_path = temp_path / "audit.db"
            common_args = [
                "--replicas", str(SAMPLES / "replicas.json"),
                "--tasks", str(SAMPLES / "tasks.json"),
                "--events", str(SAMPLES / "events.json"),
                "--db", str(db_path),
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                first_code = cli.main(
                    ["run", "--batches", str(SAMPLES / "batches.json"), *common_args]
                )
            self.assertEqual(first_code, 0)

            batches = kernel.load_json(SAMPLES / "batches.json")
            reduced_batches = [batch for batch in batches if batch["batch_id"] != "B-006"]
            reduced_path = temp_path / "batches_without_b006.json"
            reduced_path.write_text(json.dumps(reduced_batches, ensure_ascii=False), encoding="utf-8")

            with contextlib.redirect_stdout(io.StringIO()):
                second_code = cli.main(
                    ["run", "--batches", str(reduced_path), *common_args]
                )
            self.assertEqual(second_code, 0)

            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0], 5)
            self.assertIsNone(
                conn.execute("SELECT batch_id FROM batches WHERE batch_id = 'B-006'").fetchone()
            )
            deleted_history = conn.execute(
                "SELECT COUNT(*) FROM change_history WHERE batch_id = 'B-006' AND change_kind = 'batch_deleted'"
            ).fetchone()[0]
            self.assertEqual(deleted_history, 1)
            conn.close()

    def test_incremental_compare_reports_first_mismatch(self):
        analysis = load_sample_analysis()
        partial = kernel.analyze(
            kernel.normalize_batches(kernel.load_json(SAMPLES / "batches.json")),
            kernel.normalize_replicas(kernel.load_json(SAMPLES / "replicas.json")),
            kernel.normalize_tasks(kernel.load_json(SAMPLES / "tasks.json")),
            kernel.normalize_events(kernel.load_json(SAMPLES / "events.json")),
            only_batch_ids={"B-002", "B-003"},
        )
        report = kernel.compare_analyses(analysis, partial, {"B-002", "B-003"})
        self.assertEqual(report["status"], "consistent")
        self.assertIsNone(report["first_mismatch"])

        partial["batch_results"]["B-002"]["owner"]["owner_cluster_id"] = "C-WEST"
        mismatch = kernel.compare_analyses(analysis, partial, {"B-002", "B-003"})
        self.assertEqual(mismatch["status"], "mismatch")
        self.assertEqual(mismatch["first_mismatch"]["batch_id"], "B-002")
        self.assertEqual(mismatch["first_mismatch"]["field_name"], "owner_cluster_id")
        self.assertEqual(mismatch["first_mismatch"]["incremental_value"], "C-WEST")
        self.assertEqual(mismatch["first_mismatch"]["full_value"], "C-EAST")


if __name__ == "__main__":
    unittest.main(verbosity=2)
