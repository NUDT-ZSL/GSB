from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flood_gate_kernel.baseline import run_baseline
from flood_gate_kernel.compare import compare_results, validate_schedule
from flood_gate_kernel.engine import FaultInjection, SharedScanEngine
from flood_gate_kernel.generator import DEFAULT_SEED, generate_dataset
from flood_gate_kernel.planner import build_plan_bundle, load_batch


class KernelScenarioTest(unittest.TestCase):
    clean_root: Path
    corrupt_root: Path
    baseline: dict
    batch: dict
    bundle: dict

    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory(prefix="flood-kernel-test-")
        base = Path(cls.temp_dir.name)
        cls.clean_root = base / "flood_batch"
        cls.corrupt_root = base / "flood_corrupt"
        generate_dataset(cls.clean_root, seed=DEFAULT_SEED, corrupt=False)
        generate_dataset(cls.corrupt_root, seed=DEFAULT_SEED, corrupt=True)
        cls.batch = load_batch(str(cls.clean_root))
        cls.bundle = build_plan_bundle(cls.batch)
        cls.baseline = run_baseline(str(cls.clean_root), cls.batch)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def _run_shared(self, root: Path, *, faults=None, retry_limit: int = 2, slots: int = 4, baseline=None):
        engine = SharedScanEngine(
            str(root),
            slots=slots,
            retry_limit=retry_limit,
            faults=faults or FaultInjection(),
            batch=self.batch if root == self.clean_root else None,
        )
        report = engine.run(compare_baseline=baseline)
        report["schedule_audit"] = validate_schedule(
            report["schedule_sequence"], slots, report.get("stages")
        )
        self.assertTrue(report["schedule_audit"]["valid"], report["schedule_audit"]["violations"])
        self.assertTrue(
            report["schedule_audit"]["stage_barrier"]["valid"],
            report["schedule_audit"]["stage_barrier"]["violations"],
        )
        return report

    def test_sample_has_fourteen_overlapping_queries_and_fixed_counts(self) -> None:
        self.assertEqual(self.bundle["query_count"], 14)
        sharing = self.bundle["sharing_report"]
        self.assertGreater(len(sharing["exact_shared_clause_groups"]), 5)
        self.assertGreater(sharing["predicate_fragment_reuse_ratio"], 0.5)
        self.assertTrue(
            any(group["dimension"] == "station_group" for group in sharing["intersection_groups"])
        )
        self.assertTrue(
            any(group["dimension"] == "alarm_code" for group in sharing["intersection_groups"])
        )
        index = json.loads((self.clean_root / "partition_index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["sources"]["telemetry"]["total_rows"], 6917)
        self.assertEqual(index["sources"]["opening"]["total_rows"], 1444)
        self.assertEqual(index["sources"]["telemetry"]["partition_count"], 60)

    def test_deterministic_generation_bytes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="flood-kernel-determinism-") as directory:
            second = Path(directory) / "same-seed"
            generate_dataset(second, seed=DEFAULT_SEED)
            first_queries = (self.clean_root / "queries.json").read_bytes()
            second_queries = (second / "queries.json").read_bytes()
            self.assertEqual(first_queries, second_queries)
            first_csv = (self.clean_root / "telemetry/dt=2026-07-16/hour=14/telemetry-001.csv").read_bytes()
            second_csv = (second / "telemetry/dt=2026-07-16/hour=14/telemetry-001.csv").read_bytes()
            self.assertEqual(first_csv, second_csv)

    def test_clean_shared_results_match_baseline_all_groups(self) -> None:
        report = self._run_shared(self.clean_root, baseline=self.baseline)
        comparison = report["comparison"]
        self.assertEqual(comparison["status"], "match", comparison["differences"][:3])
        self.assertEqual(comparison["difference_count"], 0)
        self.assertEqual(comparison["compared_queries"], 14)
        self.assertEqual(comparison["compared_groups"], 102)
        self.assertEqual(report["trust"]["untrusted_queries"], [])

        for query_id, account in report["reuse_account"]["query_routed_rows"].items():
            baseline_query = self.baseline["results"][query_id]
            baseline_telemetry_rows = sum(
                group["telemetry_row_count"] for group in baseline_query["groups"]
            )
            baseline_opening_rows = sum(
                group["opening_count"] for group in baseline_query["groups"]
            )
            self.assertEqual(account["telemetry_routed_rows"], baseline_telemetry_rows, query_id)
            self.assertEqual(account["opening_routed_rows"], baseline_opening_rows, query_id)

        account = report["reuse_account"]
        self.assertEqual(account["shared_scan_rows_read"], 8361)
        self.assertEqual(account["baseline_scan_rows_total"], 8361 * 14)
        self.assertAlmostEqual(account["shared_scan_io_reuse_ratio"], 13 / 14, places=6)
        self.assertEqual(report["execution_invariants"]["observed_peak_slots"], 4)

    def test_scan_partition_failure_retries_only_target_split(self) -> None:
        target = "SCAN_TELEMETRY:T_20260716H14:telemetry-001"
        faults = FaultInjection(
            [{"target": "task_id", "task_id": target, "fail_attempts": 1}]
        )
        report = self._run_shared(self.clean_root, faults=faults, baseline=self.baseline)
        self.assertEqual(report["comparison"]["status"], "match")
        self.assertEqual(len(report["retry_records"]), 1)
        retry = report["retry_records"][0]
        self.assertEqual(retry["original_task_id"], target)
        self.assertEqual(retry["retry_number"], 1)
        self.assertEqual(retry["retry_status"], "succeeded")
        self.assertIn("T_20260716H14", retry["affected_partition_ids"])
        self.assertEqual(retry["affected_splits"], ["telemetry-001"])
        self.assertIn("AGG_TELEMETRY:BUCKET-00", retry["downstream_task_ids"])
        self.assertIn("MERGE_QUERY_RESULTS", retry["downstream_task_ids"])
        self.assertEqual(report["execution_invariants"]["retried_task_ids"], [target])
        self.assertTrue(report["execution_invariants"]["only_failed_tasks_retried"])
        attempts = {}
        for entry in report["schedule_sequence"]:
            attempts[entry["task_id"]] = attempts.get(entry["task_id"], 0) + 1
        self.assertEqual(attempts[target], 2)
        self.assertTrue(all(count == 1 for task_id, count in attempts.items() if task_id != target))

    def test_agg_bucket_failure_retries_only_bucket(self) -> None:
        target = "AGG_TELEMETRY:BUCKET-00"
        faults = FaultInjection(
            [{"target": "task_id", "task_id": target, "fail_attempts": 1}]
        )
        report = self._run_shared(self.clean_root, faults=faults, baseline=self.baseline)
        self.assertEqual(report["comparison"]["status"], "match")
        self.assertEqual(
            report["execution_invariants"]["retried_task_ids"], [target]
        )
        self.assertEqual(report["retry_records"][0]["retry_status"], "succeeded")
        self.assertEqual(report["retry_records"][0]["downstream_task_ids"], ["MERGE_QUERY_RESULTS"])

    def test_permanent_scan_failure_marks_only_attributed_queries(self) -> None:
        target = "SCAN_TELEMETRY:T_20260715H00:telemetry-000"
        faults = FaultInjection(
            [{"target": "task_id", "task_id": target, "fail_attempts": 99}]
        )
        report = self._run_shared(self.clean_root, faults=faults, retry_limit=1)
        untrusted = {item["query_id"] for item in report["trust"]["untrusted_queries"]}
        self.assertEqual(untrusted, {"Q01", "Q05", "Q10"})
        self.assertEqual(report["trust"]["trusted_query_ids"] and set(report["trust"]["trusted_query_ids"]),
                         {f"Q{i:02d}" for i in range(2, 15)} - {"Q05", "Q10"})
        self.assertEqual(len(report["task_failures"]), 1)
        self.assertEqual(report["task_failures"][0]["attempts"], 2)
        self.assertEqual(report["retry_records"][0]["retry_status"], "failed_exhausted")

        baseline_maps = {
            (qid, group["station_id"], group["window_id"]): group
            for qid, query in self.baseline["results"].items()
            if qid not in untrusted
            for group in query["groups"]
        }
        shared_maps = {
            (qid, group["station_id"], group["window_id"]): group
            for qid, query in report["results"].items()
            if query["status"] == "trusted"
            for group in query["groups"]
        }
        self.assertEqual(set(baseline_maps), set(shared_maps))
        for key in baseline_maps:
            for field in ("water_level_mean", "opening_count", "alarm_count"):
                self.assertEqual(baseline_maps[key][field], shared_maps[key][field], key)

    def test_corrupt_partitions_are_quarantined_and_baseline_matches(self) -> None:
        corrupt_baseline = run_baseline(str(self.corrupt_root))
        report = self._run_shared(
            self.corrupt_root,
            retry_limit=0,
            baseline=corrupt_baseline,
        )
        self.assertEqual(report["comparison"]["status"], "match", report["comparison"]["differences"][:3])
        expected_untrusted = {"Q01", "Q08", "Q10", "Q11", "Q12"}
        actual_untrusted = {item["query_id"] for item in report["trust"]["untrusted_queries"]}
        self.assertEqual(actual_untrusted, expected_untrusted)
        self.assertEqual(len(report["parse_incidents"]), 3)
        reasons = " ".join(incident["reason"] for incident in report["parse_incidents"])
        self.assertIn("not numeric", reasons)
        self.assertIn("timestamp format is illegal", reasons)
        self.assertIn("missing columns", reasons)
        by_split = {incident["split_id"]: incident for incident in report["parse_incidents"]}
        self.assertEqual(by_split["telemetry-bad-gate"]["affected_query_ids"], ["Q01", "Q10"])
        self.assertEqual(by_split["telemetry-bad-time"]["affected_query_ids"], ["Q08", "Q11"])
        self.assertEqual(by_split["telemetry-missing-gate"]["affected_query_ids"], ["Q12"])
        self.assertEqual(len(report["task_failures"]), 3)

    def test_compare_locates_first_group_difference(self) -> None:
        baseline = {"results": {"Q01": {"status": "trusted", "groups": [
            {"station_id": "S01", "window_id": "W1", "water_level_mean": 1.0,
             "opening_count": 2, "alarm_count": 3},
        ]}}}
        shared = {"results": {"Q01": {"status": "trusted", "groups": [
            {"station_id": "S01", "window_id": "W1", "water_level_mean": 1.5,
             "opening_count": 2, "alarm_count": 3},
        ]}}}
        comparison = compare_results(baseline, shared)
        self.assertEqual(comparison["status"], "mismatch")
        self.assertEqual(comparison["first_difference"]["field"], "water_level_mean")
        self.assertEqual(comparison["first_difference"]["station_id"], "S01")


if __name__ == "__main__":
    unittest.main(verbosity=2)
