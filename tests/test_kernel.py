from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np

from wastewater_norm import (
    BusinessError,
    blocked_mean_variance,
    build_error_ledger,
    fused_layer_norm_softmax,
    reference_layer_norm_softmax,
    separate_two_pass,
)
from wastewater_norm.cli import main
from wastewater_norm.runner import run_pipeline
from wastewater_norm.synthetic import generate_cases, load_config


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs" / "sample_pipeline.json"


class WelfordTests(unittest.TestCase):
    def setUp(self) -> None:
        self.matrix = np.array(
            [
                [0.2, 0.4, 0.1, 0.3, 0.25, 0.35, 0.15, 0.5, 0.05, 0.45, 0.22, 0.33, 0.18, 0.41, 0.12, 0.28, 0.36],
                [2.5] * 17,
                [12000.0, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7],
                [-7000.0, 2.0, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 3.0, 3.1, 3.2, 3.3, 3.4, 3.5],
            ],
            dtype=np.float64,
        )

    def test_blocked_welford_matches_whole_row(self) -> None:
        features = self.matrix.shape[1]
        for precision in ("fp32", "fp16", "bf16"):
            whole = blocked_mean_variance(self.matrix, features, precision)
            for block_size in (1, 2, 5, 7, 13, 17):
                blocked = blocked_mean_variance(
                    self.matrix, block_size, precision, return_blocks=True
                )
                mean_bound = 1e-5 + 1e-6 * np.abs(whole["mean"])
                var_bound = 1e-5 + 1e-6 * np.abs(whole["variance"])
                self.assertTrue(
                    np.all(np.abs(blocked["mean"] - whole["mean"]) <= mean_bound)
                )
                self.assertTrue(
                    np.all(np.abs(blocked["variance"] - whole["variance"]) <= var_bound)
                )
                records = blocked["block_records"]
                self.assertEqual(records[-1]["end"], features)
                self.assertEqual(records[-1]["tail"], features % block_size != 0)

    def test_chan_merge_with_tail_uses_actual_length(self) -> None:
        result = blocked_mean_variance(
            self.matrix, 5, "fp32", return_blocks=True
        )
        lengths = [record["length"] for record in result["block_records"]]
        self.assertEqual(lengths, [5, 5, 5, 2])
        self.assertTrue(result["block_records"][-1]["tail"])


class FusedKernelTests(unittest.TestCase):
    def setUp(self) -> None:
        rng = np.random.default_rng(4)
        self.matrix = rng.normal(size=(6, 13))
        self.matrix[0, 3] = 50000.0
        self.matrix[2, :] = 4.25
        self.matrix[4, 1] = -35000.0
        self.gamma = rng.uniform(0.6, 1.4, size=13)
        self.beta = rng.normal(0.0, 0.2, size=13)

    def test_fp32_matches_independent_fp64_reference(self) -> None:
        reference = reference_layer_norm_softmax(
            self.matrix, self.gamma, self.beta
        )
        fused = fused_layer_norm_softmax(
            self.matrix, self.gamma, self.beta, block_size=4, precision="fp32"
        )
        self.assertTrue(np.all(np.isfinite(fused.output)))
        self.assertTrue(np.all(np.isfinite(fused.logsumexp)))
        self.assertTrue(np.allclose(fused.output.sum(axis=1), 1.0, atol=2e-7))
        self.assertLess(float(np.max(np.abs(fused.output - reference.output))), 1e-6)
        self.assertLess(
            float(np.max(np.abs(fused.logsumexp - reference.logsumexp))), 1e-6
        )

    def test_extreme_values_do_not_overflow_online_softmax(self) -> None:
        matrix = np.array(
            [
                [900000.0, -900000.0, 0.1, 0.2, 0.3],
                [5.0, 5.0, 5.0, 5.0, 5.0],
            ],
            dtype=np.float64,
        )
        gamma = np.ones(5)
        beta = np.zeros(5)
        for precision in ("fp32", "fp16", "bf16"):
            result = fused_layer_norm_softmax(
                matrix, gamma, beta, block_size=2, precision=precision
            )
            self.assertTrue(np.all(np.isfinite(result.output)))
            self.assertTrue(np.all(np.isfinite(result.logsumexp)))
            self.assertFalse(np.any(np.isnan(result.output)))
            self.assertTrue(np.allclose(result.output.sum(axis=1), 1.0, atol=2e-3))

    def test_two_pass_same_fp32_math_and_memory_advantage(self) -> None:
        fused = fused_layer_norm_softmax(
            self.matrix, self.gamma, self.beta, block_size=5, precision="fp32"
        )
        two_pass = separate_two_pass(
            self.matrix, self.gamma, self.beta, block_size=5, precision="fp32"
        )
        self.assertLess(
            float(np.max(np.abs(fused.output - two_pass.output))), 1e-6
        )
        elements = self.matrix.size
        self.assertEqual(
            fused.memory_ledger["fused"]["global_matrix_data_elements"], 2 * elements
        )
        self.assertEqual(
            fused.memory_ledger["two_pass"]["global_matrix_data_elements"], 4 * elements
        )
        self.assertEqual(
            fused.memory_ledger["comparison"]["reduction_factor"], 2.0
        )
        self.assertEqual(
            sum(item["input_read_elements"] for item in fused.block_records), elements
        )
        self.assertEqual(
            sum(item["output_write_elements"] for item in fused.block_records), elements
        )

    def test_low_precision_ledger_and_correlations(self) -> None:
        reference = reference_layer_norm_softmax(
            self.matrix, self.gamma, self.beta
        )
        fp32 = fused_layer_norm_softmax(
            self.matrix, self.gamma, self.beta, 4, "fp32"
        )
        for precision in ("fp16", "bf16"):
            result = fused_layer_norm_softmax(
                self.matrix, self.gamma, self.beta, 4, precision
            )
            ledger = build_error_ledger(
                result,
                reference,
                fp32,
                self.matrix,
                self.gamma,
                self.beta,
                stats_tolerance={"atol": 1e-5, "rtol": 1e-6},
            )
            self.assertEqual(len(ledger["row_metrics"]["max_abs_error"]), 6)
            self.assertEqual(len(ledger["row_metrics"]["max_relative_error"]), 6)
            self.assertIn("row", ledger["max_abs_location"])
            self.assertIn("block", ledger["max_abs_location"])
            self.assertTrue(
                np.isfinite(ledger["logsumexp"]["max_abs_error"])
            )
            self.assertEqual(len(ledger["block_metrics"]), 4)
            self.assertEqual(len(ledger["block_records"]), 4)
            self.assertIn(
                ledger["error_attribution"]["dominant_source"],
                {"statistics_merge", "low_precision_rounding"},
            )
            self.assertGreater(
                ledger["target_vs_fp32"]["cosine_similarity_min"], 0.99
            )
            self.assertTrue(ledger["statistics_tolerance"]["passed"])
            self.assertTrue(ledger["whole_row_welford_invariance"]["passed"])
            self.assertTrue(np.isfinite(ledger["max_abs_error"]))
            self.assertTrue(np.isfinite(ledger["max_relative_error"]))


class BusinessErrorTests(unittest.TestCase):
    def test_structured_error_codes(self) -> None:
        gamma = np.ones(4)
        beta = np.zeros(4)
        cases = [
            (
                lambda: fused_layer_norm_softmax(np.empty((2, 0)), gamma, beta, 4),
                "E_EMPTY_FEATURE_DIM",
                None,
            ),
            (
                lambda: fused_layer_norm_softmax(
                    np.array([[1.0, 2.0, 3.0, 4.0], [np.nan] * 4]), gamma, beta, 4
                ),
                "E_ALL_NAN_ROW",
                1,
            ),
            (
                lambda: fused_layer_norm_softmax(
                    np.array([[1.0, np.nan, 3.0, 4.0]]), gamma, beta, 4
                ),
                "E_NONFINITE_VALUE",
                0,
            ),
            (
                lambda: fused_layer_norm_softmax(np.ones((2, 4)), gamma, beta, 5),
                "E_BLOCK_SIZE_EXCEEDS_FEATURES",
                None,
            ),
            (
                lambda: fused_layer_norm_softmax(
                    np.ones((2, 4)), gamma, beta, 4, precision="fp8"
                ),
                "E_INVALID_PRECISION",
                None,
            ),
        ]
        for operation, code, row in cases:
            with self.assertRaises(BusinessError) as caught:
                operation()
            payload = caught.exception.to_dict()
            self.assertEqual(payload["code"], code)
            self.assertIn("category", payload)
            if row is not None:
                self.assertEqual(payload["row"], row)


class SyntheticAndPipelineTests(unittest.TestCase):
    def test_generation_is_elementwise_deterministic(self) -> None:
        config = load_config(CONFIG)
        first = generate_cases(config)
        second = generate_cases(config)
        self.assertEqual(
            [case.matrix.shape for case in first],
            [(12, 37), (9, 45), (6, 29)],
        )
        for left, right in zip(first, second):
            self.assertTrue(np.array_equal(left.matrix, right.matrix))
            self.assertTrue(np.array_equal(left.gamma, right.gamma))
            self.assertTrue(np.array_equal(left.beta, right.beta))
            self.assertEqual(left.metadata["spikes"], right.metadata["spikes"])
        for case in first:
            self.assertGreaterEqual(len(case.metadata["spikes"]), 2)
            self.assertGreaterEqual(len(case.metadata["equal_rows"]), 2)
            for equal_row in case.metadata["equal_rows"]:
                row_values = case.matrix[equal_row["row"]]
                self.assertTrue(np.all(row_values == equal_row["value"]))

    def test_pipeline_writes_parseable_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output_dir = Path(temporary)
            summary = run_pipeline(
                config_path=CONFIG,
                output_dir=output_dir,
                selected_cases=["short_29_repeat"],
                block_size=8,
                precision=["fp16", "bf16"],
                comparison_block_sizes=[1, 4, 8, 16],
            )
            expected = {
                "input_matrices.npz",
                "fused_outputs.npz",
                "error_ledger.json",
                "comparison_records.json",
                "comparison_records.jsonl",
                "comparison_records.csv",
                "config_snapshot.json",
                "run_summary.json",
            }
            self.assertEqual(
                {path.name for path in output_dir.iterdir() if path.is_file()}, expected
            )
            records = json.loads(
                (output_dir / "comparison_records.json").read_text(encoding="utf-8")
            )
            ledger = json.loads(
                (output_dir / "error_ledger.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(records), 12)
            self.assertTrue(summary["ok"])
            self.assertIn("recommendation", summary)
            self.assertIn("block_records", ledger["cases"]["short_29_repeat"]["precisions"]["fp16"])
            self.assertTrue(
                all(item["stats_tolerance_passed"] for item in records)
            )
            self.assertTrue(
                all(item["whole_row_welford_passed"] for item in records)
            )

    def test_invalid_cli_precision_is_structured(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output_dir = Path(temporary)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "--config",
                        str(CONFIG),
                        "--case",
                        "short_29_repeat",
                        "--precision",
                        "fp8",
                        "--output-dir",
                        str(output_dir),
                    ]
                )
            payload = json.loads(buffer.getvalue())
            self.assertEqual(code, 2)
            self.assertEqual(payload["error"]["code"], "E_INVALID_PRECISION")
            on_disk = json.loads(
                (output_dir / "error.json").read_text(encoding="utf-8")
            )
            self.assertEqual(on_disk, payload)

    def test_cli_block_larger_than_features_is_structured(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output_dir = Path(temporary)
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "--config",
                        str(CONFIG),
                        "--case",
                        "short_29_repeat",
                        "--block-size",
                        "30",
                        "--precision",
                        "fp16",
                        "--output-dir",
                        str(output_dir),
                    ]
                )
            payload = json.loads(buffer.getvalue())
            self.assertEqual(code, 2)
            self.assertEqual(
                payload["error"]["code"], "E_BLOCK_SIZE_EXCEEDS_FEATURES"
            )
            self.assertEqual(payload["error"]["detail"]["case"], "short_29_repeat")


if __name__ == "__main__":
    unittest.main()
