"""Acceptance tests for deterministic chunking, layout, and reporting."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from workbench.config import WorkbenchConfig
from workbench.generator import (
    generate_embedding,
    generate_partition,
    validate_partition,
)
from workbench.layout import chunk_to_layout, target_shape_and_permutation
from workbench.reporting import (
    build_workbench,
    report_json,
    save_artifacts,
    write_report,
)


ROOT = Path(__file__).resolve().parents[1]


class GeneratorTests(unittest.TestCase):
    def test_same_seed_is_deterministic(self) -> None:
        first = WorkbenchConfig(seed=12345, sequence_length=37, embedding_dim=24)
        second = WorkbenchConfig(seed=12345, sequence_length=37, embedding_dim=24)
        different = WorkbenchConfig(seed=54321, sequence_length=37, embedding_dim=24)

        first_embedding = generate_embedding(first)
        second_embedding = generate_embedding(second)
        different_embedding = generate_embedding(different)

        self.assertTrue(np.array_equal(first_embedding, second_embedding))
        self.assertFalse(np.array_equal(first_embedding, different_embedding))

    def test_partition_covers_every_residue_once_and_marks_tail(self) -> None:
        blocks = generate_partition(sequence_length=37, chunk_size=8)
        coverage = validate_partition(37, 8, blocks)

        self.assertEqual(len(blocks), 5)
        self.assertEqual(blocks[-1]["start_residue"], 32)
        self.assertEqual(blocks[-1]["end_residue_exclusive"], 37)
        self.assertEqual(blocks[-1]["length"], 5)
        self.assertTrue(blocks[-1]["is_tail_remainder"])
        self.assertTrue(coverage["valid"])
        self.assertEqual(coverage["doubly_covered_residue_count"], 0)
        self.assertEqual(coverage["uncovered_residue_indices"], [])

    def test_partition_without_remainder_has_no_tail_block(self) -> None:
        blocks = generate_partition(sequence_length=32, chunk_size=8)
        self.assertFalse(any(block["is_tail_remainder"] for block in blocks))
        self.assertTrue(validate_partition(32, 8, blocks)["valid"])


class OperatorTests(unittest.TestCase):
    def test_gelu_chunked_matches_whole_reference_with_remainder(self) -> None:
        config = WorkbenchConfig(
            seed=20261204,
            sequence_length=97,
            embedding_dim=48,
            chunk_size=16,
            activation="gelu",
            heads=4,
        )
        result = build_workbench(config)
        activation_comparison = result.report["comparisons"]["activation"]
        transpose_comparison = result.report["comparisons"]["transpose"]

        self.assertTrue(
            np.array_equal(result.chunked_activation, result.reference_activation)
        )
        self.assertTrue(
            np.array_equal(
                result.chunked_transpose, result.reference_transpose
            )
        )
        self.assertEqual(activation_comparison["max_abs_error"], 0.0)
        self.assertEqual(transpose_comparison["max_abs_error"], 0.0)
        self.assertEqual(
            activation_comparison["mismatch_count_above_tolerance"], 0
        )
        self.assertEqual(
            transpose_comparison["mismatch_count_above_tolerance"], 0
        )

        tail = result.report["tail_validation"]
        self.assertTrue(tail["present"])
        self.assertEqual(
            tail["integer_remainder_formula"], "sequence_length % chunk_size"
        )
        self.assertEqual(tail["actual_tail_length"], 1)
        self.assertEqual(tail["expected_tail_length"], 1)
        self.assertTrue(tail["marked_in_activation_comparison"])
        self.assertTrue(tail["marked_in_transpose_comparison"])
        self.assertEqual(len(tail["tail_activation_values"]), 1)
        self.assertEqual(len(tail["tail_activation_values"][0]), 48)

        for block in result.report["activation_result"]["per_block"]:
            if config.activation == "gelu":
                self.assertEqual(
                    set(block["intermediates"]),
                    {"scaled_input", "erf_scaled", "cdf"},
                )
            self.assertIn("near_saturation", block)
            self.assertGreater(block["memory"]["total_read_bytes"], 0)
            self.assertGreater(block["memory"]["total_write_bytes"], 0)

    def test_relu_and_alternate_layout(self) -> None:
        config = WorkbenchConfig(
            seed=77,
            sequence_length=37,
            embedding_dim=24,
            chunk_size=8,
            activation="relu",
            heads=3,
            target_layout="heads_sequence_head_dim",
        )
        result = build_workbench(config)
        expected_shape = (3, 37, 8)

        self.assertEqual(result.chunked_transpose.shape, expected_shape)
        self.assertTrue(result.chunked_transpose.flags.c_contiguous)
        self.assertTrue(
            np.array_equal(result.chunked_transpose, result.reference_transpose)
        )
        self.assertEqual(result.report["comparisons"]["activation"]["max_abs_error"], 0.0)
        self.assertEqual(result.report["comparisons"]["transpose"]["max_abs_error"], 0.0)
        self.assertTrue(
            result.report["transpose_result"]["provenance"][
                "target_flat_index_runs_are_non_overlapping"
            ]
        )

    def test_chunk_layout_is_c_contiguous_and_uses_target_strides(self) -> None:
        config = WorkbenchConfig(
            sequence_length=17,
            embedding_dim=20,
            chunk_size=5,
            heads=5,
        )
        block = np.arange(5 * 20, dtype=np.float64).reshape(5, 20)
        layout = chunk_to_layout(block, config)
        shape, _ = target_shape_and_permutation(config)

        self.assertEqual(layout.values.shape, (5, 4, 5))
        self.assertTrue(layout.values.flags.c_contiguous)
        self.assertEqual(layout.values.dtype, np.dtype("float64"))
        self.assertEqual(shape, (5, 4, 17))


class ReportTests(unittest.TestCase):
    def test_report_is_byte_stable_for_deterministic_mode(self) -> None:
        config = WorkbenchConfig(
            seed=314159,
            sequence_length=59,
            embedding_dim=32,
            chunk_size=12,
            activation="gelu",
            heads=4,
        )
        first = build_workbench(config)
        second = build_workbench(config)

        self.assertEqual(report_json(first.report), report_json(second.report))
        self.assertEqual(
            report_json(first.report),
            report_json(json.loads(report_json(first.report))),
        )

    def test_report_memory_accounting_totals_reconcile(self) -> None:
        config = WorkbenchConfig(
            seed=99,
            sequence_length=31,
            embedding_dim=18,
            chunk_size=6,
            activation="relu",
            heads=3,
        )
        result = build_workbench(config)
        accounting = result.report["memory_timing_accounting"]

        self.assertEqual(len(accounting["blocks"]), 6)
        self.assertEqual(
            accounting["totals"]["read_bytes"],
            sum(block["combined"]["read_bytes"] for block in accounting["blocks"]),
        )
        self.assertEqual(
            accounting["totals"]["write_bytes"],
            sum(block["combined"]["write_bytes"] for block in accounting["blocks"]),
        )
        self.assertEqual(
            accounting["totals"]["estimated_ns"],
            sum(block["combined"]["estimated_ns"] for block in accounting["blocks"]),
        )

    def test_artifacts_and_json_round_trip(self) -> None:
        config = WorkbenchConfig(
            seed=2718,
            sequence_length=41,
            embedding_dim=16,
            chunk_size=7,
            activation="gelu",
            heads=2,
        )
        result = build_workbench(config)
        with tempfile.TemporaryDirectory() as directory:
            directory_path = Path(directory)
            report_path = write_report(result.report, directory_path / "report.json")
            artifact_paths = save_artifacts(result, directory_path / "artifacts")

            loaded_report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertEqual(
                loaded_report["result_summary"]["activation_max_abs_error"], 0.0
            )
            self.assertTrue(
                loaded_report["result_summary"]["partition_covers_sequence_once"]
            )
            self.assertTrue(
                np.array_equal(
                    np.load(artifact_paths["chunked_activation"]),
                    result.chunked_activation,
                )
            )
            self.assertTrue(
                np.array_equal(
                    np.load(artifact_paths["chunked_transpose"]),
                    result.chunked_transpose,
                )
            )

    def test_cli_reports_are_identical_across_processes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "first.json"
            second = Path(directory) / "second.json"
            command = [
                sys.executable,
                str(ROOT / "run_workbench.py"),
                "--seed",
                "8080",
                "--sequence-length",
                "53",
                "--embedding-dim",
                "20",
                "--chunk-size",
                "9",
                "--activation",
                "gelu",
                "--heads",
                "5",
                "--no-artifacts",
            ]
            subprocess.run(
                command + ["--report", str(first)],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                command + ["--report", str(second)],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                first.read_bytes(),
                second.read_bytes(),
            )


if __name__ == "__main__":
    unittest.main()
