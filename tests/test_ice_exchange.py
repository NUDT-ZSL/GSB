from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ice_exchange.kernel import IceExchangeKernel
from ice_exchange.samples import initialize_database, generate_samples
from ice_exchange.store import fetch_active_rows


REPO_ROOT = Path(__file__).resolve().parents[1]


class IceExchangeKernelTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.db_path = self.root / "kernel.db"
        initialize_database(self.db_path, 42)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_validation_conflicts_and_out_of_bounds(self) -> None:
        with IceExchangeKernel(self.db_path, seed=42) as kernel:
            validation = kernel.validate_all()
            reports = {
                report["batch_id"]: report
                for report in validation["batches"]
            }
            good = reports["batch_20251215_ok"]
            self.assertTrue(good["swap_eligible"])
            self.assertEqual(good["structural_differences"], [])

            bad_type = reports["batch_20251215_bad_type"]
            self.assertFalse(bad_type["swap_eligible"])
            self.assertEqual(
                bad_type["structural_differences"][0]["kind"],
                "column_type",
            )
            self.assertEqual(
                bad_type["structural_differences"][0]["field"],
                "version",
            )

            boundary = reports["batch_20251215_boundary"]
            self.assertEqual(
                boundary["structural_differences"][0]["kind"],
                "partition_boundary_check",
            )
            self.assertEqual(len(boundary["data_violations"]), 2)

            outside = reports["batch_20251220_outside"]
            self.assertFalse(outside["swap_eligible"])
            self.assertEqual(outside["error_code"], "E_BATCH_OUT_OF_BOUNDS")

            conflicts = kernel.detect_all_conflicts()
            conflict_reports = {
                report["batch_id"]: report
                for report in conflicts["batches"]
            }
            conflict_batch = conflict_reports["batch_20251215_conflicts"]
            self.assertTrue(conflict_batch["has_conflicts"])
            conflict_types = {
                conflict["conflict_type"]
                for conflict in conflict_batch["conflicts"]
            }
            self.assertIn("intra_batch_duplicate", conflict_types)
            self.assertIn("cross_partition_existing", conflict_types)
            self.assertEqual(
                conflict_batch["recommendation"]["action"],
                "reject_whole_batch",
            )

    def test_exchange_index_fault_rebuild_and_visibility(self) -> None:
        with IceExchangeKernel(self.db_path, seed=42) as kernel:
            keys = kernel.visibility_keys("batch_20251215_ok")
            pre_active_rows = fetch_active_rows(kernel.connection)
            visibility_before = kernel.capture_visibility(
                "before_commit", keys=keys
            )
            access_before = kernel.capture_access_path(
                "before_exchange", keys=keys
            )
            exchange = kernel.perform_exchange("batch_20251215_ok")
            self.assertTrue(exchange["partition"]["exchange_landed"])
            self.assertFalse(
                exchange["global_index"]["unique_index_present_after"]
            )

            post_active_rows = fetch_active_rows(kernel.connection)
            visibility_after = kernel.capture_visibility(
                "after_commit", keys=keys
            )
            access_after = kernel.capture_access_path(
                "after_exchange", keys=keys
            )
            faults = kernel.detect_index_faults()
            self.assertEqual(faults["affected_index_entry_count"], 3)
            self.assertEqual(
                {(issue["part_no"], issue["version"]) for issue in faults["issues"]},
                {("ICE-1002", 1), ("ICE-2002", 1), ("ICE-3001", 1)},
            )

            rebuild = kernel.rebuild_global_index()
            self.assertTrue(rebuild["rebuilt"])
            self.assertTrue(rebuild["direct_hit_verified"])
            visibility_rebuilt = kernel.capture_visibility(
                "after_rebuild", keys=keys
            )
            access_rebuilt = kernel.capture_access_path(
                "after_rebuild", keys=keys
            )
            comparison = kernel.compare_visibility(
                visibility_before,
                visibility_after,
                pre_active_rows,
                post_active_rows,
                after_rebuild_snapshot=visibility_rebuilt,
            )
            self.assertTrue(comparison["pre_snapshot_consistent"])
            self.assertFalse(comparison["post_snapshot_consistent"])
            self.assertEqual(
                {
                    (item["part_no"], item["version"], item["issue"])
                    for item in comparison["inconsistent_keys"]
                },
                {
                    ("ICE-1002", 1, "duplicate_rows"),
                    ("ICE-2002", 1, "missing_row"),
                },
            )
            self.assertTrue(comparison["after_rebuild_consistent"])

            access_comparison = kernel.compare_access_paths(
                access_before, access_after, access_rebuilt
            )
            self.assertGreater(access_comparison["fallback_key_count"], 0)
            self.assertTrue(
                access_comparison["all_fallback_queries_recovered"]
            )

    def test_failure_rollback_restores_rows_and_index_exactly(self) -> None:
        with IceExchangeKernel(self.db_path, seed=42) as kernel:
            result = kernel.simulate_failure_rollback(
                rollback_db_path=self.root / "rollback.db",
                journal_path=self.root / "journal.json",
                batch_id="batch_20251215_ok",
            )
            self.assertTrue(result["restored"])
            self.assertEqual(result["unrestored_entries"], [])
            self.assertTrue(
                result["verification"]["partition_rows_identical"]
            )
            self.assertTrue(
                result["verification"]["index_entries_identical"]
            )
            self.assertTrue(result["verification"]["unique_index_restored"])

    def test_sample_generation_is_seeded(self) -> None:
        first = generate_samples(42)
        second = generate_samples(42)
        other = generate_samples(7)
        self.assertEqual(
            [spec.batch_id for spec in first],
            [spec.batch_id for spec in second],
        )
        self.assertEqual(
            first[0].records,
            second[0].records,
        )
        self.assertNotEqual(first[0].records, other[0].records)


class IceExchangeCliTest(unittest.TestCase):
    def test_replay_is_byte_identical_and_errors_have_business_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            root = Path(tempdir)
            command = [
                sys.executable,
                "main.py",
                "run",
                "--seed",
                "42",
                "--db",
                str(root / "cli.db"),
                "--snapshot-dir",
                str(root / "snapshots"),
                "--rollback-db",
                str(root / "rollback.db"),
                "--journal",
                str(root / "journal.json"),
                "--pretty",
            ]
            first = subprocess.run(
                command,
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )
            second = subprocess.run(
                command,
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertEqual(first.stdout, second.stdout)
            payload = json.loads(first.stdout)
            self.assertEqual(payload["exit_code"], 0)
            self.assertEqual(payload["status"], "ok")

            bad_batch = subprocess.run(
                [
                    sys.executable,
                    "main.py",
                    "run",
                    "--batch",
                    "batch_20251220_outside",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(bad_batch.returncode, 12)
            self.assertIn("E_BATCH_OUT_OF_BOUNDS", bad_batch.stderr)


if __name__ == "__main__":
    unittest.main()
