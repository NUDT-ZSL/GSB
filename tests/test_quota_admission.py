from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "quota_admission.py"
PHASE1 = ROOT / "samples" / "edge_cases" / "phase1"
PHASE2 = ROOT / "samples" / "edge_cases" / "phase2"
CONFLICT = ROOT / "samples" / "duplicate_conflict"

sys.path.insert(0, str(ROOT))
import quota_admission as q  # noqa: E402


EXPECTED_PHASE1_REMAINING = {
    "camera-a": {
        "cpu_millicores": 500,
        "memory_mib": 560,
        "ephemeral_storage_mib": 644,
    },
    "camera-b": {
        "cpu_millicores": 0,
        "memory_mib": 1072,
        "ephemeral_storage_mib": 2096,
    },
    "camera-c": {
        "cpu_millicores": 800,
        "memory_mib": 412,
        "ephemeral_storage_mib": 948,
    },
    "operators": {
        "cpu_millicores": 4000,
        "memory_mib": 3072,
        "ephemeral_storage_mib": 2048,
    },
}


class QuotaAdmissionTests(unittest.TestCase):
    def test_fixed_order_admission_and_attribution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            ledger = Path(temporary) / "ledger.sqlite"
            report, exit_code = q.run_batch(
                input_dir=PHASE1,
                ledger_path=ledger,
                batch_id="fixed-phase1",
            )
            self.assertEqual(exit_code, 0)
            self.assertEqual(report["code"], "OK")
            self.assertTrue(report["reference_check"]["ok"])
            self.assertEqual(
                [item["request_id"] for item in report["decision_order"]],
                [
                    "req-c-special",
                    "req-a-high",
                    "req-a-tie",
                    "req-b-tie",
                    "req-b-over",
                    "req-ops-bulk",
                    "req-c-cpu",
                    "req-c-ns",
                    "req-early-low",
                    "req-a-storage",
                ],
            )
            self.assertEqual(report["ordinal_map"]["req-a-tie"], 3)
            self.assertEqual(report["ordinal_map"]["req-b-tie"], 4)
            causes = {
                item["request_id"]: item["cause"]
                for item in report["rejections"]
            }
            self.assertEqual(causes["req-b-over"], "namespace_quota")
            self.assertEqual(causes["req-ops-bulk"], "cluster_capacity")
            self.assertEqual(causes["req-c-ns"], "namespace_quota")
            self.assertEqual(causes["req-a-storage"], "namespace_quota")
            rejections = {
                item["request_id"]: item for item in report["rejections"]
            }
            self.assertEqual(
                rejections["req-b-over"]["leading_occupancy_count"],
                2,
            )
            self.assertEqual(
                rejections["req-ops-bulk"]["leading_occupancy_count"],
                4,
            )
            self.assertEqual(
                rejections["req-c-ns"]["leading_occupancy_count"],
                2,
            )
            self.assertEqual(
                rejections["req-a-storage"]["leading_occupancy_count"],
                2,
            )
            self.assertEqual(
                rejections["req-ops-bulk"]["blockers"][0]["required"],
                2500,
            )
            self.assertEqual(
                rejections["req-ops-bulk"]["blockers"][0]["cluster_remaining"],
                2000,
            )
            self.assertEqual(
                rejections["req-ops-bulk"]["blockers"][0]["cluster_shortfall"],
                500,
            )
            self.assertEqual(report["remaining"], EXPECTED_PHASE1_REMAINING)
            self.assertEqual(
                report["cluster_remaining"],
                {
                    "cpu_millicores": 300,
                    "memory_mib": 340,
                    "ephemeral_storage_mib": 3400,
                },
            )
            duplicate_dimensions = {
                (item["namespace"], item["resource"])
                for item in report["duplicate_quota_declarations"]
            }
            self.assertEqual(
                duplicate_dimensions,
                {
                    ("camera-a", "cpu_millicores"),
                    ("camera-a", "memory_mib"),
                    ("camera-a", "ephemeral_storage_mib"),
                },
            )

    def test_release_timeout_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            ledger = Path(temporary) / "ledger.sqlite"
            phase1, _ = q.run_batch(
                input_dir=PHASE1,
                ledger_path=ledger,
                batch_id="phase1",
            )
            phase2, exit_code = q.run_batch(
                input_dir=PHASE2,
                ledger_path=ledger,
                batch_id="phase2",
            )
            self.assertEqual(exit_code, 0)
            self.assertTrue(phase1["reference_check"]["ok"])
            self.assertTrue(phase2["reference_check"]["ok"])
            release_codes = [
                (item["request_id"], item["code"])
                for item in phase2["release_results"]
            ]
            self.assertEqual(
                release_codes,
                [
                    ("req-a-high", "OK_RELEASED"),
                    ("req-a-high", "E_RELEASE_ALREADY_RELEASED"),
                    ("req-does-not-exist", "E_RELEASE_NOT_FOUND"),
                ],
            )
            self.assertEqual(
                [(item["request_id"], item["code"]) for item in phase2["timeout_results"]],
                [("req-b-tie", "OK_TIMEOUT")],
            )
            self.assertEqual(
                [item["request_id"] for item in phase2["deferred_releases"]],
                ["req-b-after"],
            )
            self.assertEqual(
                phase2["release_results"][1]["resources"],
                q._zero_resources(),
            )
            self.assertEqual(
                phase2["release_results"][2]["resources"],
                q._zero_resources(),
            )
            self.assertEqual(
                phase2["remaining"],
                {
                    "camera-a": {
                        "cpu_millicores": 1500,
                        "memory_mib": 2096,
                        "ephemeral_storage_mib": 3144,
                    },
                    "camera-b": {
                        "cpu_millicores": 500,
                        "memory_mib": 1272,
                        "ephemeral_storage_mib": 2296,
                    },
                    "camera-c": {
                        "cpu_millicores": 800,
                        "memory_mib": 412,
                        "ephemeral_storage_mib": 948,
                    },
                    "operators": {
                        "cpu_millicores": 4000,
                        "memory_mib": 3072,
                        "ephemeral_storage_mib": 2048,
                    },
                },
            )
            verification, verify_code = q.verify_batch(
                input_dir=PHASE2,
                ledger_path=ledger,
                batch_id="phase2",
            )
            self.assertEqual(verify_code, 0)
            self.assertTrue(verification["reference_check"]["ok"])
            self.assertTrue(verification["decision_ledger_check"]["ok"])
            historical, historical_code = q.verify_batch(
                input_dir=PHASE1,
                ledger_path=ledger,
                batch_id="phase1",
            )
            self.assertEqual(historical_code, 0)
            self.assertTrue(historical["reference_check"]["ok"])
            connection = sqlite3.connect(ledger)
            event_codes = {
                row[0]
                for row in connection.execute(
                    "SELECT code FROM ledger_events WHERE batch_id = 'phase2'"
                )
            }
            connection.close()
            self.assertEqual(
                event_codes,
                {
                    "OK_RELEASED",
                    "E_RELEASE_ALREADY_RELEASED",
                    "E_RELEASE_NOT_FOUND",
                    "OK_TIMEOUT",
                },
            )

    def test_duplicate_quota_is_not_silently_resolved(self) -> None:
        with self.assertRaises(q.BusinessError) as caught:
            q.load_input(CONFLICT)
        self.assertEqual(caught.exception.code, q.E_DUP_QUOTA)
        conflicts = caught.exception.details["conflicts"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["namespace"], "camera-x")
        self.assertEqual(conflicts[0]["resource"], "cpu_millicores")
        self.assertEqual(len(conflicts[0]["sources"]), 2)
        self.assertTrue(any("squad-x" in source for source in conflicts[0]["sources"]))

    def test_conflict_within_one_quota_mapping(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "quota.json").write_text(
                json.dumps(
                    {
                        "schema_version": "2",
                        "namespace": "camera-z",
                        "source_id": "single-document",
                        "quota": {
                            "cpu_cores": 2,
                            "cpu_millicores": 1500,
                            "memory_mib": 1024,
                            "ephemeral_storage_mib": 1024,
                        },
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(q.BusinessError) as caught:
                q.load_input(root)
            self.assertEqual(caught.exception.code, q.E_DUP_QUOTA)

    def test_crash_recovery_matches_uninterrupted_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            crashed_ledger = root / "crashed.sqlite"
            clean_ledger = root / "clean.sqlite"
            environment = dict(os.environ)
            environment.pop("QUOTA_ADMISSION_FAILPOINT", None)
            crashed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "run",
                    "--input",
                    str(PHASE1),
                    "--ledger",
                    str(crashed_ledger),
                    "--batch-id",
                    "crash-batch",
                    "--failpoint",
                    "before-commit",
                ],
                cwd=ROOT,
                env=environment,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(crashed.returncode, 137)
            connection = sqlite3.connect(crashed_ledger)
            status_before = connection.execute(
                "SELECT status FROM batches WHERE batch_id = 'crash-batch'"
            ).fetchone()[0]
            connection.close()
            self.assertEqual(status_before, "running")
            recovered, exit_code = q.run_batch(
                input_dir=PHASE1,
                ledger_path=crashed_ledger,
                batch_id="rerun-batch",
            )
            clean, clean_exit = q.run_batch(
                input_dir=PHASE1,
                ledger_path=clean_ledger,
                batch_id="clean-batch",
            )
            self.assertEqual(exit_code, 0)
            self.assertEqual(clean_exit, 0)
            self.assertEqual(
                [
                    (item["batch_id"], item["status"])
                    for item in recovered["recovered_unknown_batches"]
                ],
                [("crash-batch", "unknown")],
            )
            self.assertEqual(recovered["remaining"], clean["remaining"])
            self.assertEqual(
                [(item["request_id"], item["decision"]) for item in recovered["decisions"]],
                [(item["request_id"], item["decision"]) for item in clean["decisions"]],
            )

    def test_incompatible_ledger_version_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            ledger = Path(temporary) / "future.sqlite"
            connection = sqlite3.connect(ledger)
            connection.execute(
                "CREATE TABLE ledger_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO ledger_meta(key, value) VALUES ('ledger_version', '999')"
            )
            connection.execute("PRAGMA user_version = 999")
            connection.commit()
            connection.close()
            with self.assertRaises(q.BusinessError) as caught:
                q.Ledger(ledger)
            self.assertEqual(caught.exception.code, q.E_LEDGER_VERSION)

    def test_reference_path_detects_tampering(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            ledger = Path(temporary) / "ledger.sqlite"
            q.run_batch(
                input_dir=PHASE1,
                ledger_path=ledger,
                batch_id="tamper-source",
            )
            connection = sqlite3.connect(ledger)
            connection.execute(
                "UPDATE occupancies SET cpu_millicores = cpu_millicores + 1 "
                "WHERE request_id = 'req-a-high'"
            )
            connection.commit()
            connection.close()
            report, exit_code = q.verify_batch(
                input_dir=PHASE1,
                ledger_path=ledger,
                batch_id="tamper-source",
            )
            self.assertEqual(exit_code, q.EXIT_LEDGER)
            self.assertEqual(report["code"], q.E_LEDGER)
            self.assertEqual(report["first_mismatch"]["namespace"], "camera-a")
            self.assertEqual(
                report["first_mismatch"]["resource"],
                "cpu_millicores",
            )


if __name__ == "__main__":
    unittest.main()
