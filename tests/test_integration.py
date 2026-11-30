from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rtfilter.bloom import BloomFilter
from rtfilter.config import FilterConfig
from rtfilter.engine import RuntimeFilterRunner
from rtfilter.plan import QueryPlan


ROOT = Path(__file__).resolve().parents[1]


class IntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        subprocess.run(
            [sys.executable, str(ROOT / "scripts/prepare_data.py")],
            cwd=ROOT,
            check=True,
            stdout=subprocess.DEVNULL,
        )

    def test_main_run_matches_baseline_and_records_ledgers(self) -> None:
        plan = QueryPlan.load(
            ROOT / "plans/clearing_join_plan.json", ROOT / "data"
        )
        config = FilterConfig.load(ROOT / "config/filter_config.json")
        with tempfile.TemporaryDirectory() as tmp:
            runner = RuntimeFilterRunner(plan, config, Path(tmp))
            report = runner.run()
            self.assertTrue(report["accepted"])
            self.assertEqual(report["status"], "PASS_WITH_WARNINGS")
            summary = report["partition_summary"]
            self.assertEqual(summary["partitions"], 8)
            self.assertEqual(summary["readable_partitions"], 7)
            self.assertEqual(summary["pruned_partitions"], 5)
            self.assertGreater(summary["rows_cut"], 0)
            self.assertEqual(
                summary["rows_cut"],
                summary["total_rows"] - summary["rows_retained"],
            )
            self.assertEqual(
                report["result_summary"]["verification_mismatches"], 0
            )

            by_id = {
                opp["opportunity_id"]: opp for opp in report["opportunities"]
            }
            self.assertTrue(by_id["rf_merchant_id"]["eligible"])
            self.assertTrue(by_id["rf_merchant_code"]["eligible"])
            self.assertEqual(
                by_id["rf_batch_no"]["reason_code"], "BUILD_KEY_HAS_NULL"
            )

            db = Path(report["artifacts"]["database"])
            conn = sqlite3.connect(db)
            conn.row_factory = sqlite3.Row
            try:
                applied = list(
                    conn.execute(
                        """
                        SELECT * FROM filter_ledger
                        WHERE applied=1 AND actual_fpr > 0
                        """
                    )
                )
                self.assertTrue(applied)
                for row in applied:
                    self.assertLessEqual(
                        row["actual_fpr"], config.max_false_positive_rate
                    )
                    self.assertIsNotNone(row["filter_version"])
                    blob_path = Path(tmp) / row["filter_blob_path"]
                    self.assertTrue(blob_path.exists())
                    restored = BloomFilter.from_bytes(blob_path.read_bytes())
                    self.assertEqual(restored.bit_count, row["filter_bit_count"])
                    self.assertEqual(
                        restored.hash_count, row["filter_hash_count"]
                    )
                    self.assertLessEqual(
                        row["filter_memory_bytes"], config.memory_limit_bytes
                    )
                codes = {
                    row["code"] for row in conn.execute("SELECT code FROM error_ledger")
                }
                self.assertIn("STATS_COLUMN_MISSING", codes)
                self.assertIn("PARTITION_UNREADABLE", codes)
                self.assertIn("BUILD_KEY_HAS_NULL", codes)
                verify = conn.execute(
                    "SELECT status FROM verification_ledger"
                ).fetchall()
                self.assertTrue(all(row["status"] == "PASS" for row in verify))
                filtered = conn.execute(
                    "SELECT COUNT(*) AS n FROM profit_summary"
                ).fetchone()["n"]
                baseline = conn.execute(
                    "SELECT COUNT(*) AS n FROM baseline_summary"
                ).fetchone()["n"]
                self.assertEqual(filtered, baseline)
            finally:
                conn.close()
            self.assertTrue(
                (Path(tmp) / "query_result.json").exists()
            )
            self.assertTrue(
                (Path(tmp) / "opportunities.json").exists()
            )

    def test_zero_capacity_falls_back_without_stopping_query(self) -> None:
        plan = QueryPlan.load(
            ROOT / "plans/clearing_join_plan.json", ROOT / "data"
        )
        config = FilterConfig.from_dict(
            {
                "filter": {
                    "capacity": 0,
                    "target_false_positive_rate": 0.01,
                    "memory_limit_bytes": 16384,
                    "max_false_positive_rate": 0.05,
                    "hash_seed": "zero",
                },
                "scan": {"fallback_estimated_hit_ratio": 0.5},
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            runner = RuntimeFilterRunner(plan, config, Path(tmp))
            report = runner.run()
            self.assertTrue(report["accepted"])
            reasons = {
                opp["opportunity_id"]: opp["reason_code"]
                for opp in report["opportunities"]
            }
            self.assertEqual(
                reasons["rf_merchant_id"], "FILTER_CAPACITY_ZERO"
            )
            self.assertEqual(
                reasons["rf_merchant_code"], "FILTER_CAPACITY_ZERO"
            )
            self.assertEqual(reasons["rf_batch_no"], "BUILD_KEY_HAS_NULL")
            self.assertTrue(
                all(row["applied"] == 0 for row in report["filter_ledger"])
            )
            self.assertIn(
                "FILTER_CAPACITY_ZERO",
                {row["code"] for row in report["errors"]},
            )
            self.assertEqual(report["partition_summary"]["rows_cut"], 0)

    def test_fpr_ceiling_reverts_partition_to_full_scan(self) -> None:
        plan = QueryPlan.load(
            ROOT / "plans/clearing_join_plan.json", ROOT / "data"
        )
        config = FilterConfig.from_dict(
            {
                "filter": {
                    "capacity": 128,
                    "target_false_positive_rate": 0.01,
                    "memory_limit_bytes": 16384,
                    "max_false_positive_rate": 0.0001,
                    "hash_seed": "strict-fpr",
                },
                "scan": {"fallback_estimated_hit_ratio": 0.5},
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            runner = RuntimeFilterRunner(plan, config, Path(tmp))
            report = runner.run()
            self.assertTrue(report["accepted"])
            self.assertIn(
                "FALSE_POSITIVE_RATE_EXCEEDED",
                {row["code"] for row in report["errors"]},
            )
            self.assertTrue(
                any(
                    row["fallback_code"] == "FALSE_POSITIVE_RATE_EXCEEDED"
                    for row in report["filter_ledger"]
                )
            )
            fallback_partitions = [
                row
                for row in report["partition_ledger"]
                if "FALSE_POSITIVE_RATE_EXCEEDED" in row["fallback_reasons_json"]
            ]
            self.assertTrue(fallback_partitions)
            self.assertTrue(
                all(row["rows_cut"] == 0 for row in fallback_partitions)
            )

    def test_corrupted_dispatched_filter_falls_back(self) -> None:
        class CorruptDispatchRunner(RuntimeFilterRunner):
            def _build_filters(self) -> None:
                super()._build_filters()
                for opp in self.opportunities:
                    if opp.filter_blob:
                        blob = bytearray(opp.filter_blob)
                        blob[-1] ^= 0xFF
                        opp.filter_blob = bytes(blob)

        plan = QueryPlan.load(
            ROOT / "plans/clearing_join_plan.json", ROOT / "data"
        )
        config = FilterConfig.load(ROOT / "config/filter_config.json")
        with tempfile.TemporaryDirectory() as tmp:
            runner = CorruptDispatchRunner(plan, config, Path(tmp))
            report = runner.run()
            self.assertTrue(report["accepted"])
            self.assertIn(
                "FILTER_DESERIALIZE_FAILED",
                {row["code"] for row in report["errors"]},
            )
            self.assertTrue(
                any(
                    row["fallback_code"] == "FILTER_DESERIALIZE_FAILED"
                    for row in report["filter_ledger"]
                )
            )
            self.assertEqual(report["partition_summary"]["rows_cut"], 0)

    def test_mismatch_rejects_formal_result(self) -> None:
        class BrokenRunner(RuntimeFilterRunner):
            def _row_passes(self, row, active_opps) -> bool:
                if row.get("merchant_id") == 100001:
                    return False
                return super()._row_passes(row, active_opps)

        plan = QueryPlan.load(
            ROOT / "plans/clearing_join_plan.json", ROOT / "data"
        )
        config = FilterConfig.load(ROOT / "config/filter_config.json")
        with tempfile.TemporaryDirectory() as tmp:
            runner = BrokenRunner(plan, config, Path(tmp))
            report = runner.run()
            self.assertFalse(report["accepted"])
            self.assertTrue(
                any(
                    row["code"] == "RESULT_MISMATCH" for row in report["errors"]
                )
            )
            self.assertTrue(
                (Path(tmp) / "query_result_rejected.json").exists()
            )
            conn = sqlite3.connect(Path(tmp) / "clearing_run.sqlite")
            try:
                names = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
            finally:
                conn.close()
            self.assertNotIn("profit_summary", names)
            self.assertNotIn("error_detail", names)

    def test_missing_dimension_key_does_not_abort_other_partitions(self) -> None:
        raw = json.loads(
            (ROOT / "plans/clearing_join_plan.json").read_text(encoding="utf-8")
        )
        raw["plan_id"] = "missing_dim_key_no_abort"
        raw["joins"][0]["keys"][0]["build_key"]["column"] = "missing_dim_key"
        config = FilterConfig.load(ROOT / "config/filter_config.json")
        with tempfile.TemporaryDirectory() as tmp:
            plan_path = Path(tmp) / "plan.json"
            plan_path.write_text(
                json.dumps(raw, ensure_ascii=False), encoding="utf-8"
            )
            plan = QueryPlan.load(plan_path, ROOT / "data")
            runner = RuntimeFilterRunner(plan, config, Path(tmp) / "out")
            report = runner.run()
            self.assertTrue(report["accepted"])
            self.assertIn(
                "DIM_KEY_COLUMN_MISSING",
                {row["code"] for row in report["errors"]},
            )
            self.assertGreater(report["partition_summary"]["readable_partitions"], 0)


if __name__ == "__main__":
    unittest.main()
