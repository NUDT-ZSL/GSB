from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from pq_retrieval.attribution import attribute_queries
from pq_retrieval.config import Config
from pq_retrieval.cli import build_parser
from pq_retrieval.errors import DimensionSegmentError
from pq_retrieval.evaluate import apply_thresholds
from pq_retrieval.generator import SampleData, generate_sample, load_sample
from pq_retrieval.index import InvertedIndex
from pq_retrieval.pipeline import run_pipeline, verify_determinism
from pq_retrieval.quantization import encode_queries, quantize_library
from pq_retrieval.search import exact_search, retrieve_query_candidates
from pq_retrieval.store import compare_batches, load_batch


def tiny_config(tmp: Path, **overrides) -> Config:
    params = dict(
        master_seed=101,
        sample_seed=202,
        codebook_seed=303,
        dimension=12,
        library_size=40,
        query_count=8,
        group_count=3,
        local_anchors_per_group=2,
        noise_scale=0.35,
        query_noise_factor=0.8,
        segments=4,
        codebook_size=4,
        kmeans_max_iterations=30,
        top_k=3,
        recall_threshold=0.9,
        relative_error_threshold=0.2,
        expansion_rule="hamming_adc_bucket_scan",
        probe_segments=1,
        probe_codewords_per_segment=2,
        probe_bucket_limit=8,
        batch_id="test_batch",
        output_root=str(tmp / "outputs"),
        data_root=str(tmp / "data"),
        sample_filename="tiny_sample.npz",
    )
    params.update(overrides)
    return Config(**params).validate()


class ConfigAndErrorTests(unittest.TestCase):
    def test_dimension_not_divisible_reports_business_code(self) -> None:
        with self.assertRaises(DimensionSegmentError) as context:
            Config(dimension=33, segments=8).validate()
        error = context.exception
        self.assertEqual(error.business_code, "E_DIM_NOT_DIVISIBLE")
        self.assertEqual(error.details["dimension"], 33)
        self.assertEqual(error.details["segments"], 8)
        self.assertEqual(error.details["remainder"], 1)
        self.assertIn("33", error.message)
        self.assertIn("8", error.message)

    def test_unknown_config_field_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text(json.dumps({"dimension": 12, "segments": 4, "unknown": True}), encoding="utf-8")
            with self.assertRaises(Exception):
                Config.from_json(path)

    def test_config_option_works_before_or_after_subcommand(self) -> None:
        before = build_parser().parse_args(["--config", "configs/default.json", "run"])
        after = build_parser().parse_args(["run", "--config", "configs/default.json"])
        self.assertEqual(before.command, "run")
        self.assertEqual(before.config, "configs/default.json")
        self.assertEqual(after.command, "run")
        self.assertEqual(after.config, "configs/default.json")


class GeneratorTests(unittest.TestCase):
    def test_deterministic_shape_truth_and_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            config = tiny_config(tmp)
            first = generate_sample(config)
            second = generate_sample(config)
            np.testing.assert_array_equal(first.library_features, second.library_features)
            np.testing.assert_array_equal(first.query_features, second.query_features)
            self.assertEqual(first.library_size, 40)
            self.assertEqual(first.query_count, 8)
            self.assertEqual(first.dimension, 12)
            self.assertEqual(len(first.library_ids), 40)
            self.assertEqual(len(first.query_ids), 8)
            self.assertTrue(all(0 <= index < 40 for neighbors in first.truth_neighbor_indices for index in neighbors))
            self.assertEqual(len(first.truth_neighbor_indices), 8)

            sample_path = tmp / "sample.npz"
            first.save(sample_path)
            loaded = load_sample(sample_path)
            np.testing.assert_array_equal(loaded.library_features, first.library_features)
            self.assertEqual(loaded.library_ids, first.library_ids)
            self.assertEqual(loaded.truth_neighbor_indices, first.truth_neighbor_indices)

    def test_noise_and_size_parameters_change_sample(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            low = generate_sample(tiny_config(tmp, noise_scale=0.05, library_size=30, query_count=4))
            high = generate_sample(tiny_config(tmp, noise_scale=0.9, library_size=30, query_count=4))
            self.assertEqual(low.library_size, 30)
            self.assertEqual(high.query_count, 4)
            self.assertFalse(np.array_equal(low.library_features, high.library_features))
            self.assertLess(
                np.mean(np.var(low.library_features, axis=0)),
                np.mean(np.var(high.library_features, axis=0)),
            )


class QuantizationIndexTests(unittest.TestCase):
    def test_quantization_reconstruction_and_bucket_invariant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            config = tiny_config(Path(tmp_name))
            sample = generate_sample(config)
            quantization = quantize_library(sample.library_features, config)
            query_quantization = encode_queries(sample.query_features, quantization)

            self.assertEqual(quantization.codebooks.shape, (4, 4, 3))
            self.assertEqual(quantization.codes.shape, (40, 4))
            self.assertTrue(np.all((quantization.codes >= 0) & (quantization.codes < 4)))
            self.assertEqual(query_quantization.distance_tables_sq.shape, (8, 4, 4))

            expected_reconstruction = np.concatenate(
                [quantization.codebooks[m][quantization.codes[:, m]] for m in range(4)],
                axis=1,
            )
            np.testing.assert_allclose(quantization.reconstructed, expected_reconstruction)
            expected_errors = np.sum(
                (sample.library_features - quantization.reconstructed) ** 2, axis=1
            )
            np.testing.assert_allclose(quantization.reconstruction_errors_sq, expected_errors)

            index = InvertedIndex.build(
                quantization.codes, sample.library_ids, codebook_size=config.codebook_size
            )
            self.assertEqual(sum(record.vector_count for record in index.records), 40)
            assigned = sorted(index_vector for record in index.records for index_vector in record.vector_indices)
            self.assertEqual(assigned, list(range(40)))
            for record in index.records:
                codes = quantization.codes[record.vector_indices]
                self.assertTrue(np.all(codes == np.asarray(record.bucket_key)))
            audit = index.combo_conflict_audit()
            self.assertEqual(audit["conflict_count"], 0)
            self.assertEqual(index.statistics()["nonempty_bucket_count"], len(index.records))

    def test_exact_search_tie_uses_item_number(self) -> None:
        sample = SampleData(
            library_features=np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]]),
            query_features=np.array([[0.0, 0.0]]),
            library_ids=["LIB_000001", "LIB_000002", "LIB_000003"],
            query_ids=["QRY_000001"],
            library_item_numbers=np.array([1, 2, 3]),
            query_item_numbers=np.array([1]),
            group_indices=np.zeros(3, dtype=np.int64),
            local_anchor_indices=np.zeros(3, dtype=np.int64),
            group_labels=["GROUP_01"],
            local_anchor_labels=["ANCHOR_001"],
            truth_primary_indices=np.array([0]),
            truth_neighbor_indices=[[0, 1, 2]],
            generator_params={},
        )
        neighbors, matrix = exact_search(sample, top_k=2)
        self.assertEqual([row["item_id"] for row in neighbors[0]], ["LIB_000001", "LIB_000002"])
        np.testing.assert_allclose(matrix[0], [0.0, 1.0, 1.0])

    def test_empty_candidate_returns_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            config = tiny_config(Path(tmp_name))
            sample = generate_sample(config)
            quantization = quantize_library(sample.library_features, config)
            query_quantization = encode_queries(sample.query_features, quantization)
            empty_index = InvertedIndex.build(
                np.empty((0, config.segments), dtype=np.int64),
                [],
                codebook_size=config.codebook_size,
            )
            result = retrieve_query_candidates(0, sample, query_quantization, empty_index, config)
            self.assertEqual(result.candidates, [])
            self.assertIsNotNone(result.empty_diagnostic)
            self.assertEqual(result.empty_diagnostic["diagnostic_code"], "E_EMPTY_PROBE_CANDIDATES")
            self.assertIn("suggested_actions", result.empty_diagnostic)


class PipelinePersistenceEvaluationTests(unittest.TestCase):
    def test_pipeline_persistence_threshold_recompute_and_batch_compare(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            config = tiny_config(tmp)
            result = run_pipeline(config, save=True)
            self.assertTrue(result.batch_dir.exists())
            for filename in [
                "codebooks.json",
                "buckets.json",
                "code_combo_conflicts.json",
                "approx_results.json",
                "evaluation.json",
                "attribution.json",
                "query_candidates.csv",
                "vector_codes.csv",
            ]:
                self.assertTrue((result.batch_dir / filename).exists(), filename)

            for approx in result.approx_results:
                distances = [row["distance_squared"] for row in approx["neighbors"]]
                self.assertEqual(distances, sorted(distances))
                self.assertEqual(approx["truncation_position"], min(config.top_k, approx["candidate_count"]))

            loaded = load_batch(config.batch_id, config.output_root)
            np.testing.assert_array_equal(loaded.quantization.codes, result.quantization.codes)
            self.assertEqual(len(loaded.index.records), len(result.index.records))

            strict = apply_thresholds(
                json.loads(json.dumps(result.evaluation)),
                recall_threshold=1.0,
                relative_error_threshold=0.0,
            )
            self.assertEqual(strict["summary"]["over_tolerance_query_count"], config.query_count)
            loose = apply_thresholds(
                json.loads(json.dumps(result.evaluation)),
                recall_threshold=0.0,
                relative_error_threshold=10.0,
            )
            self.assertEqual(loose["summary"]["over_tolerance_query_count"], 0)

            attribution = attribute_queries(
                result.sample,
                result.quantization,
                result.query_quantization,
                result.index,
                result.candidate_results,
                result.approx_results,
                result.evaluation,
                config,
            )
            self.assertIn("queries", attribution)
            self.assertIn("segment_hotspot_ranking", attribution["summary"])

            v2_config = tiny_config(
                tmp,
                batch_id="test_batch_v2",
                segments=6,
                codebook_size=4,
                codebook_seed=404,
                probe_segments=2,
                probe_bucket_limit=16,
            )
            run_pipeline(v2_config, save=True)
            comparison_path = tmp / "comparison.json"
            comparison = compare_batches(
                config.batch_id,
                v2_config.batch_id,
                output_root=config.output_root,
                output_path=comparison_path,
            )
            self.assertTrue(comparison_path.exists())
            self.assertTrue(comparison["sample_feature_identical"])
            self.assertEqual(comparison["common_item_count"], config.library_size)
            self.assertEqual(
                comparison["code_combo_or_bucket_group_changed_count"], config.library_size
            )
            self.assertEqual(len(comparison["group_change_records"]), config.library_size)

    def test_fixed_seed_pipeline_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            config = tiny_config(Path(tmp_name), batch_id="determinism_test")
            first = run_pipeline(config, save=False)
            second = run_pipeline(config, save=False)
            np.testing.assert_array_equal(first.quantization.codebooks, second.quantization.codebooks)
            np.testing.assert_array_equal(first.quantization.codes, second.quantization.codes)
            self.assertEqual(
                json.dumps(first.evaluation["queries"], sort_keys=True, default=str),
                json.dumps(second.evaluation["queries"], sort_keys=True, default=str),
            )

    def test_verify_determinism_report_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_name:
            config = tiny_config(Path(tmp_name), batch_id="verify_test")
            report = verify_determinism(config)
            self.assertEqual(report["status"], "passed", report["checks"])
            self.assertTrue((Path(config.output_root) / "acceptance_report.json").exists())


if __name__ == "__main__":
    unittest.main()
