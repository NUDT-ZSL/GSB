from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from water_trace.cache import ClockCache, LRUKCache
from water_trace.trace_io import load_page_map, load_trace


ROOT = Path(__file__).resolve().parents[1]


class ReplacementPolicyTests(unittest.TestCase):
    def test_clock_eviction_sequence(self) -> None:
        cache = ClockCache(2, [], hand_start=0)
        decisions = [
            cache.demand(1, 1),
            cache.demand(2, 2),
            cache.demand(3, 3),
            cache.demand(2, 4),
            cache.demand(4, 5),
        ]
        self.assertEqual(
            [decision.outcome for decision in decisions],
            ["miss", "miss", "miss", "hit", "miss"],
        )
        self.assertEqual(
            [decision.evicted_page_no for decision in decisions],
            [None, None, 1, None, 2],
        )

    def test_lru_k_protects_page_with_second_reference(self) -> None:
        cache = LRUKCache(2, [], k=2)
        decisions = [
            cache.demand(1, 1),
            cache.demand(2, 2),
            cache.demand(1, 3),
            cache.demand(3, 4),
            cache.demand(4, 5),
        ]
        self.assertEqual(decisions[2].outcome, "hit")
        self.assertEqual(decisions[3].evicted_page_no, 2)
        self.assertEqual(decisions[4].evicted_page_no, 3)
        self.assertIn(1, cache.residents())


class TraceMappingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.page_map = load_page_map(ROOT / "data" / "page_map.json")
        cls.bundle = load_trace(ROOT / "data" / "access_trace.jsonl", cls.page_map)

    def test_duplicate_records_are_merged(self) -> None:
        self.assertEqual(len(self.bundle.raw_events), 517)
        self.assertEqual(len(self.bundle.canonical_events), 511)
        self.assertEqual(
            sum(len(group["dropped"]) for group in self.bundle.duplicate_groups), 6
        )
        for group in self.bundle.duplicate_groups:
            self.assertTrue(group["dropped"])
            self.assertTrue(
                all(
                    dropped["duplicate_of"] == group["kept_record_id"]
                    for dropped in group["dropped"]
                )
            )

    def test_unused_prefetch_pages_are_marked(self) -> None:
        self.assertEqual(self.bundle.unused_prefetch_pages, {2160, 2161})
        unused_items = [
            item
            for item in self.bundle.prefetch_audit_items
            if item["status"] == "unused"
        ]
        self.assertEqual(len(unused_items), 2)
        self.assertTrue(all(item["used_by_demand_seq"] is None for item in unused_items))


class EndToEndReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.report_path = cls.root / "tuning_report.json"
        cls.markdown_path = cls.root / "tuning_report.md"
        cls.artifact_dir = cls.root / "artifacts"
        cls.verification_path = cls.root / "verification.json"
        command = [
            sys.executable,
            str(ROOT / "main.py"),
            "--output",
            str(cls.report_path),
            "--markdown",
            str(cls.markdown_path),
            "--artifact-dir",
            str(cls.artifact_dir),
        ]
        completed = subprocess.run(
            command,
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        if completed.returncode != 0:
            raise AssertionError(completed.stdout + completed.stderr)
        cls.report = json.loads(cls.report_path.read_text(encoding="utf-8"))

        verify_command = [
            sys.executable,
            str(ROOT / "verify_report.py"),
            "--report",
            str(cls.report_path),
            "--output",
            str(cls.verification_path),
        ]
        completed_verify = subprocess.run(
            verify_command,
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        if completed_verify.returncode != 0:
            raise AssertionError(completed_verify.stdout + completed_verify.stderr)
        cls.verification = json.loads(cls.verification_path.read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_partition_capacity_is_exact_and_hot_pages_fit(self) -> None:
        plan = self.report["partition_plan"]
        self.assertEqual(sum(plan["plan"].values()), 80)
        for row in plan["partitions"]:
            if row["hot_page_count"]:
                self.assertGreaterEqual(
                    row["allocated_capacity"], row["hot_page_count"]
                )

    def test_clock_baseline_is_polluted_and_partition_improves(self) -> None:
        clock = self.report["strategies"]["clock"]
        pollution = clock["pollution"]["prefetch_on"]
        self.assertEqual(pollution["hot_pages_evicted_count"], 14)
        self.assertEqual(pollution["strict_hot_pollution_ratio"], 1.0)

        comparison = clock["partition_comparison"]["prefetch_on"]
        self.assertEqual(
            comparison["before_unpartitioned"]["hot_probe_hit_rate"], 0.75
        )
        self.assertEqual(comparison["after_partitioned"]["hot_probe_hit_rate"], 1.0)
        self.assertGreater(
            comparison["alarm_tail_latency"]["p95_improvement_ms"], 0
        )
        self.assertTrue(self.report["recommendation"]["verified_partition_improvement"])

    def test_prefetch_evaluation_matches_thresholds(self) -> None:
        clock = self.report["strategies"]["clock"]["prefetch_evaluation"]
        policy = clock["policy"]
        self.assertEqual(clock["unused_distinct_pages"], 2)
        self.assertGreater(clock["demand_misses_saved"], 0)
        self.assertTrue(policy["enabled_recommendation"])
        self.assertTrue(all(policy["criteria"].values()))
        self.assertEqual(policy["unused_prefetch_peak_resident_pages"], 2)

    def test_dedupe_and_prefetch_error_sensitivity(self) -> None:
        clock = self.report["strategies"]["clock"]
        dedupe = clock["dedupe_sensitivity"]
        self.assertFalse(dedupe["rates_equal"])
        self.assertNotEqual(dedupe["raw_hit_rate"], dedupe["canonical_hit_rate"])
        sensitivity = clock["prefetch_error_sensitivity"]
        self.assertFalse(sensitivity["conclusion_flips"])
        self.assertEqual(
            sensitivity["prefetch_error_inclusive_pollution"]["numerator_pages"], 16
        )

    def test_independent_verifier_passes_every_check(self) -> None:
        self.assertTrue(self.verification["ok"])
        self.assertGreater(self.verification["check_count"], 80)
        self.assertEqual(self.verification["failed_check_count"], 0)

    def test_markdown_and_artifacts_exist(self) -> None:
        self.assertTrue(self.markdown_path.exists())
        self.assertIn(
            "供水管网页访问迹调优报告",
            self.markdown_path.read_text(encoding="utf-8"),
        )
        required = [
            self.artifact_dir / "mapping_ledger.json",
            self.artifact_dir / "canonical_schedule.jsonl",
            self.artifact_dir / "partition_plan.json",
            self.artifact_dir / "clock_unpartitioned_prefetch_on" / "operations.jsonl",
            self.artifact_dir / "clock_partitioned_prefetch_on" / "evictions.csv",
        ]
        for path in required:
            self.assertTrue(path.exists(), path)


if __name__ == "__main__":
    unittest.main()

