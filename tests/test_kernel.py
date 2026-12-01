import json
import tempfile
import unittest
from pathlib import Path

from pathology_kernel.audit import audit_directory
from pathology_kernel.comparison import compare_shard_results, first_difference, shard_snapshot
from pathology_kernel.generator import generate_sample
from pathology_kernel.incremental import run_all_scenarios
from pathology_kernel.io_utils import load_dataset
from pathology_kernel.pipeline import analyze_dataset
from pathology_kernel.policy import derive_route, merge_ranges, normalize_route
from pathology_kernel.verify import run_verification


class PolicyTests(unittest.TestCase):
    def test_route_uses_layer_and_size(self):
        self.assertEqual(
            derive_route({"storage_layer": "EDGE_CACHE", "size_bytes": 10 * 1024**2}),
            "HIT",
        )
        self.assertEqual(
            derive_route({"storage_layer": "EDGE_CACHE", "size_bytes": 40 * 1024**2}),
            "ORIGIN",
        )
        self.assertEqual(
            derive_route({"storage_layer": "OBJECT_STORAGE", "size_bytes": 1024}),
            "ORIGIN",
        )

    def test_marker_aliases_and_ranges(self):
        self.assertEqual(normalize_route("cache-hit"), "HIT")
        self.assertEqual(normalize_route("miss"), "ORIGIN")
        self.assertEqual(merge_ranges([3, 1, 2, 8, 9, 20]), [[1, 3], [8, 9], [20, 20]])


class EndToEndSampleTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp_dir.name) / "data"
        self.summary = generate_sample(self.data_dir)
        self.dataset = load_dataset(self.data_dir / "input")
        self.result = analyze_dataset(self.dataset)
        self.truth = json.loads((self.data_dir / "truth.json").read_text(encoding="utf-8"))

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_generated_scale_and_required_fixtures(self):
        self.assertEqual(self.summary["shard_count"], 1200)
        self.assertEqual(self.summary["failure_truth_count"], 27)
        self.assertTrue((self.data_dir / "updates" / "new_events_001.jsonl").exists())
        self.assertTrue((self.data_dir / "updates" / "mutation_capacity.json").exists())
        self.assertTrue((self.data_dir / "updates" / "mutation_job_reassign.json").exists())

    def test_conservation_and_independent_audit(self):
        self.assertTrue(self.result["conservation"]["passed"])
        audit = audit_directory(self.data_dir, self.result)
        self.assertTrue(audit["passed"])
        self.assertEqual(audit["shard_access_total"], audit["event_total"])
        self.assertLessEqual(audit["origin_total"], audit["shard_access_total"])

    def test_hot_ranking_and_failure_truth(self):
        ranking_view = [
            (item["shard_id"], item["rank"], item["access_count"], item["origin_count"])
            for item in self.result["hot_ranking"]
        ]
        truth_view = [
            (item["shard_id"], item["rank"], item["access_count"], item["origin_count"])
            for item in self.truth["expected_hot_ranking"]
        ]
        self.assertEqual(ranking_view, truth_view)

        failures = {item["event_id"]: item for item in self.result["failure_classifications"]}
        for event_id, expected in self.truth["expected_failure_classifications"].items():
            self.assertEqual(failures[event_id]["classification"], expected)

    def test_incremental_scenarios_match_full(self):
        report = run_all_scenarios(self.data_dir, self.dataset, self.result)
        self.assertTrue(report["all_scenarios_match"])
        for scenario in report["scenarios"]:
            self.assertEqual(scenario["shard_comparison"]["divergent_shard_count"], 0)
            self.assertTrue(scenario["all_match"])

    def test_verification_report_passes(self):
        report = run_verification(self.data_dir)
        self.assertTrue(report["passed"], report)

    def test_comparison_locates_first_divergent_field(self):
        full_snapshot = shard_snapshot(self.result, "SHARD-0001")
        stale_snapshot = json.loads(json.dumps(full_snapshot))
        stale_snapshot["hot_ranking_metric"]["access_count"] += 1
        difference = first_difference(full_snapshot, stale_snapshot)
        self.assertIsNotNone(difference)
        self.assertEqual(difference["field"], "hot_ranking_metric.access_count")

        local_result = json.loads(json.dumps(self.result))
        for metric in local_result["shard_metrics"]:
            if metric["shard_id"] == "SHARD-0002":
                metric["origin_count"] -= 1
                metric["origin_ratio_exact"] = "999/999"
        comparison = compare_shard_results(self.result, local_result)
        self.assertFalse(comparison["no_divergence"])
        self.assertEqual(comparison["first_divergent_shard_id"], "SHARD-0002")
        self.assertEqual(comparison["first_difference"]["field"], "hot_ranking_metric.origin_count")


if __name__ == "__main__":
    unittest.main()
