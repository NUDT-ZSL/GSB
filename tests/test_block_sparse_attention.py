from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np

from block_sparse_attention.attention import (
    block_sparse_attention_forward,
    project_sample,
)
from block_sparse_attention.config import normalize_config
from block_sparse_attention.errors import ConfigError
from block_sparse_attention.generator import generate_molecular_samples
from block_sparse_attention.index import build_sparse_index
from block_sparse_attention.metrics import (
    build_compute_account,
    compare_attention_outputs,
    evaluate_key_atom_pairs,
)
from block_sparse_attention.reference import full_attention_reference
from block_sparse_attention.runner import run_experiment, write_result_json


BASE_CONFIG = {
    "num_graphs": 3,
    "min_nodes": 8,
    "max_nodes": 24,
    "embedding_dim": 16,
    "block_size": 4,
    "sparsity": 0.5,
    "random_seed": 42,
    "key_pair_count": 6,
}


class GeneratorTests(unittest.TestCase):
    def test_fixed_seed_and_sparsity_independent_sample(self) -> None:
        first = generate_molecular_samples(3, 8, 24, 16, 4, 0.5, 42)
        second = generate_molecular_samples(3, 8, 24, 16, 4, 0.75, 42)

        self.assertEqual(first.hashes(), second.hashes())
        self.assertTrue(
            np.array_equal(first.node_embeddings, second.node_embeddings)
        )
        self.assertTrue(np.array_equal(first.adjacency, second.adjacency))
        self.assertTrue(
            first.node_embeddings.tobytes() == second.node_embeddings.tobytes()
        )
        self.assertTrue(first.adjacency.tobytes() == second.adjacency.tobytes())

    def test_tail_blocks_and_padding(self) -> None:
        sample = generate_molecular_samples(4, 5, 19, 12, 4, 0.5, 7)
        block = sample.block_config
        self.assertEqual(block.num_blocks, block.block_start.size)
        self.assertEqual(int(sample.node_valid_mask.sum()), sum(block.block_valid_length))
        self.assertTrue(np.all(block.block_valid_length > 0))
        self.assertTrue(np.all(block.block_valid_length <= block.block_size))
        self.assertGreater(len(block.tail_block_indices), 0)
        for block_index in block.tail_block_indices:
            start = int(block.block_start[block_index])
            length = int(block.block_valid_length[block_index])
            self.assertFalse(bool(sample.node_valid_mask[start + length : start + 4].any()))


class ValidationTests(unittest.TestCase):
    def assert_bad_config(self, override: dict, field: str) -> None:
        raw = dict(BASE_CONFIG)
        raw.update(override)
        with self.assertRaises(ConfigError) as context:
            normalize_config(raw)
        self.assertEqual(context.exception.code, "E_BAD_CONFIG")
        self.assertEqual(context.exception.field, field)

    def test_block_size_must_be_positive_integer(self) -> None:
        self.assert_bad_config({"block_size": 0}, "block_size")
        self.assert_bad_config({"block_size": 3.5}, "block_size")

    def test_sparsity_range(self) -> None:
        self.assert_bad_config({"sparsity": -0.1}, "sparsity")
        self.assert_bad_config({"sparsity": 1.1}, "sparsity")

    def test_embedding_divisibility(self) -> None:
        self.assert_bad_config({"embedding_dim": 10, "block_size": 4}, "embedding_dim")

    def test_top_k_above_key_block_count(self) -> None:
        raw = dict(BASE_CONFIG)
        raw.update(
            {
                "num_graphs": 1,
                "min_nodes": 4,
                "max_nodes": 4,
                "sparsity": 0.0,
                "top_k": 2,
            }
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ConfigError) as context:
                run_experiment(raw, directory)
        self.assertEqual(context.exception.code, "E_BAD_CONFIG")
        self.assertEqual(context.exception.field, "top_k")


class OperatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sample = generate_molecular_samples(3, 8, 24, 16, 4, 0.5, 42)
        cls.projections = project_sample(cls.sample)
        cls.index = build_sparse_index(
            cls.sample.block_config,
            cls.projections.query,
            cls.projections.key,
            top_k=4,
            sparsity=0.75,
            local_window_blocks=1,
            global_block_offsets=(0,),
            attention_score_scale=1.0,
        )
        cls.sparse = block_sparse_attention_forward(
            cls.projections.query,
            cls.projections.key,
            cls.projections.value,
            cls.index,
            cls.sample.block_config,
            attention_score_scale=1.0,
        )
        cls.reference = full_attention_reference(
            cls.projections.query,
            cls.projections.key,
            cls.projections.value,
            cls.sample.block_config,
            attention_score_scale=1.0,
        )

    def test_sparse_index_shape_and_local_global(self) -> None:
        self.assertEqual(
            self.index.indices.shape,
            (self.sample.block_config.num_blocks, 4),
        )
        for query_block, row in enumerate(self.index.indices):
            self.assertEqual(row.size, 4)
            self.assertEqual(len(set(row.tolist())), 4)
            self.assertTrue(np.all(np.diff(row) > 0))
            self.assertIn(query_block, row.tolist())
            graph = int(self.sample.block_config.block_graph_ids[query_block])
            graph_start = int(
                self.sample.block_config.graph_block_offsets[graph]
            )
            self.assertIn(graph_start, row.tolist())
        summary = self.index.summary()
        self.assertTrue(summary["all_queries_have_local_block"])
        self.assertTrue(summary["all_queries_have_global_block"])

    def test_attention_is_finite_and_tail_rows_are_zero(self) -> None:
        self.assertTrue(self.sparse.all_finite)
        self.assertTrue(self.reference.all_finite)
        valid_rows = self.sample.node_valid_mask
        invalid_rows = ~valid_rows
        self.assertTrue(np.all(self.sparse.output[invalid_rows] == 0.0))
        self.assertTrue(np.all(self.reference.output[invalid_rows] == 0.0))
        valid_row_sums = self.sparse.attention_weights[valid_rows].sum(axis=1)
        self.assertTrue(
            np.allclose(
                valid_row_sums,
                np.ones_like(valid_row_sums),
                atol=1e-12,
                rtol=0.0,
            )
        )

    def test_error_and_key_pairs_within_tolerance(self) -> None:
        errors = compare_attention_outputs(
            self.sparse.output,
            self.reference.output,
            self.sample.node_valid_mask,
            tolerance=1e-3,
        )
        self.assertTrue(errors["within_tolerance"])
        self.assertTrue(errors["sparse_finite"])
        self.assertLess(errors["max_abs_error"], 1e-3)

        pairs = evaluate_key_atom_pairs(
            self.sample.key_atom_pairs,
            self.sparse.attention_weights,
            self.reference.attention_weights,
            self.sample.block_config,
            tolerance=1e-3,
        )
        self.assertTrue(pairs["all_pair_weights_within_tolerance"])
        self.assertTrue(pairs["all_pair_rows_within_tolerance"])

    def test_all_masked_rows_are_deterministic_zero(self) -> None:
        all_masked = np.zeros(
            (self.sample.block_config.num_nodes, self.sample.block_config.num_nodes),
            dtype=np.bool_,
        )
        sparse = block_sparse_attention_forward(
            self.projections.query,
            self.projections.key,
            self.projections.value,
            self.index,
            self.sample.block_config,
            attention_score_scale=1.0,
            attention_adjacency=all_masked,
        )
        reference = full_attention_reference(
            self.projections.query,
            self.projections.key,
            self.projections.value,
            self.sample.block_config,
            attention_score_scale=1.0,
            attention_adjacency=all_masked,
        )
        self.assertTrue(sparse.all_finite)
        self.assertTrue(reference.all_finite)
        self.assertTrue(np.all(sparse.output == 0.0))
        self.assertTrue(np.all(reference.output == 0.0))

    def test_compute_account(self) -> None:
        account = build_compute_account(
            self.index,
            self.sample.block_config,
            self.sparse,
            self.reference,
            layer_name="test_layer",
        )
        self.assertEqual(account["query_block_count"], self.index.num_query_blocks)
        self.assertEqual(account["key_block_count"], self.index.num_key_blocks)
        self.assertEqual(
            account["computed_sparse_block_pairs"],
            self.index.num_query_blocks * self.index.top_k,
        )
        self.assertAlmostEqual(
            account["skipped_key_block_ratio"],
            1.0 - self.index.top_k / self.index.num_key_blocks,
        )
        self.assertEqual(len(account["per_query_block"]), self.index.num_query_blocks)
        self.assertEqual(len(account["per_key_block"]), self.index.num_key_blocks)


class RunnerAndCliTests(unittest.TestCase):
    def test_two_sparsities_reproducible_and_ordered(self) -> None:
        config = dict(BASE_CONFIG)
        config["sparsity_configs"] = [0.75, 0.5]
        with tempfile.TemporaryDirectory() as directory:
            result = run_experiment(config, directory)
            self.assertTrue(result["ok"])
            self.assertEqual(result["run_count"], 2)
            self.assertTrue(result["comparison"]["same_sample_across_runs"])
            self.assertTrue(result["comparison"]["all_runs_deterministic"])
            for run in result["runs"]:
                self.assertTrue(run["reproducibility"]["deterministic"])
                self.assertEqual(
                    run["effective_config"]["top_k"],
                    int(np.ceil((1.0 - run["config"]["sparsity"]) * run["effective_config"]["num_key_blocks"])),
                )
                self.assertEqual(
                    len(run["sparse_index"]["indices"]),
                    run["effective_config"]["num_query_blocks"],
                )
                self.assertTrue(all(
                    len(row) == run["effective_config"]["top_k"]
                    for row in run["sparse_index"]["indices"]
                ))
            ordered = result["comparison"]["ordered_by_sparsity"]
            self.assertEqual(
                [item["sparsity"] for item in ordered],
                [0.5, 0.75],
            )
            write_result_json(result, directory)
            self.assertTrue((Path(directory) / "result.json").is_file())
            self.assertTrue(
                (
                    Path(directory)
                    / "artifacts"
                    / "run_00"
                    / "sparse_index.npy"
                ).is_file()
            )

    def test_cli_invalid_config_writes_error_json_and_stderr(self) -> None:
        config = dict(BASE_CONFIG)
        config["block_size"] = 0
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)
            config_path = directory_path / "bad.json"
            output_path = directory_path / "out"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            completed = subprocess.run(
                [
                    sys.executable,
                    "main.py",
                    "--config",
                    str(config_path),
                    "--output-dir",
                    str(output_path),
                ],
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertIn("E_BAD_CONFIG", completed.stderr)
            self.assertIn("block_size", completed.stderr)
            result = json.loads(
                (output_path / "result.json").read_text(encoding="utf-8")
            )
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"]["code"], "E_BAD_CONFIG")
            self.assertEqual(result["error"]["field"], "block_size")


if __name__ == "__main__":
    unittest.main()
