from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from photo_repartition.config import (
    DEFAULT_MIN_SAMPLE,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_SEED,
    DEFAULT_SKEW_THRESHOLD,
)
from photo_repartition.parser import parse_metadata
from photo_repartition.persistence import ResultStore, file_fingerprint
from photo_repartition.pipeline import PipelineConfig, run_pipeline
from photo_repartition.stats import directory_statistics
from photo_repartition.synthesize import generate_dataset


class EndToEndTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.data_dir = root / "data"
        self.store_dir = root / "store"
        self.manifest = generate_dataset(data_dir=self.data_dir, seed=DEFAULT_SEED)

    def _config(self) -> PipelineConfig:
        return PipelineConfig(
            data_dir=self.data_dir,
            store_dir=self.store_dir,
            seed=DEFAULT_SEED,
            sample_rate=DEFAULT_SAMPLE_RATE,
            min_sample=DEFAULT_MIN_SAMPLE,
            skew_threshold=DEFAULT_SKEW_THRESHOLD,
        )

    def test_dataset_parse_and_directory_stats_match_manifest(self) -> None:
        parse_result = parse_metadata(self.data_dir / "metadata.tsv")
        self.assertEqual(
            parse_result.accepted_count, self.manifest["expected_valid_records"]
        )
        self.assertEqual(
            parse_result.rejected_count, self.manifest["expected_rejected_records"]
        )

        stats = directory_statistics(parse_result.accepted)
        for label, expected in self.manifest["expected_directory_stats"].items():
            self.assertEqual(stats[label].replica_count, expected["replica_count"])
            self.assertEqual(stats[label].total_bytes, expected["total_bytes"])

    def test_repartition_satisfies_acceptance_criteria(self) -> None:
        bundle = run_pipeline(self._config())

        self.assertTrue(bundle["uniqueness_check"]["exactly_once"])
        self.assertTrue(bundle["split_conservation"]["all_conserved"])
        self.assertTrue(bundle["byte_conservation"]["conserved"])
        self.assertTrue(bundle["partition_level_balance"]["strictly_improved"])
        self.assertTrue(bundle["balance_comparison"]["strictly_improved"])
        self.assertGreater(
            bundle["balance_comparison"]["before_byte_max_avg_ratio"],
            bundle["balance_comparison"]["after_byte_max_avg_ratio"],
        )
        self.assertGreaterEqual(len(bundle["overload_decisions"]), 1)

        expected_total = self.manifest["expected_directory_stats"]
        total_bytes = sum(item["total_bytes"] for item in expected_total.values())
        self.assertEqual(
            bundle["byte_conservation"]["before_total_bytes"], total_bytes
        )
        self.assertEqual(
            bundle["byte_conservation"]["after_total_bytes"], total_bytes
        )

        for label, detail in bundle["split_conservation"]["details"].items():
            self.assertTrue(detail["no_duplicates"])
            self.assertTrue(detail["no_missing"])
            self.assertTrue(detail["bytes_conserved"])

    def test_persistence_queries_and_deterministic_reruns(self) -> None:
        run_pipeline(self._config())
        store = ResultStore(self.store_dir)
        assignments = store.read("replica_assignments.json")
        sample_replica_id = next(iter(assignments))
        queried = store.query_replica(sample_replica_id)
        self.assertEqual(queried["current_node"], assignments[sample_replica_id]["current_node"])

        node = queried["current_node"]
        node_replicas = store.query_node(node)
        self.assertIn(sample_replica_id, node_replicas)

        before = {
            path.name: file_fingerprint(path)
            for path in sorted(self.store_dir.glob("*"))
            if path.is_file()
        }
        run_pipeline(self._config())
        after = store.fingerprints()
        self.assertEqual(before, after)

    def test_sampling_low_confidence_override_uses_exact_bytes(self) -> None:
        bundle = run_pipeline(self._config())
        low_confidence = bundle["sampling_estimation"]["low_confidence_directories"]
        for label in low_confidence:
            estimate = bundle["sampling_estimation"]["estimates"][label]
            self.assertTrue(estimate["low_confidence"])
            self.assertEqual(estimate["effective_bytes"], estimate["true_bytes"])
            self.assertIn(label, bundle["low_confidence_overrides"])


if __name__ == "__main__":
    unittest.main()
