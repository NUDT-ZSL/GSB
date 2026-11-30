from __future__ import annotations

import json
import math
from pathlib import Path
import tempfile
import unittest

import numpy as np

from topk_nucleus.core import chunked_topk, nucleus_sample, stable_softmax
from topk_nucleus.errors import OperatorError
from topk_nucleus.inputs import load_inputs, parse_config, parse_data
from topk_nucleus.pipeline import execute, run_kernel
from topk_nucleus.quantization import quantize_logits
from topk_nucleus.reference import reference_run
from topk_nucleus.reporting import stable_json_text


ROOT = Path(__file__).resolve().parents[1]


class TopKTests(unittest.TestCase):
    def test_ties_use_value_descending_then_index_ascending(self) -> None:
        values = [2.0, 5.0, 2.0, 5.0, 1.0, 5.0, 2.0]
        for block_size in (1, 2, 3, 4, 7, 20):
            result = chunked_topk(values, 4, block_size)
            self.assertEqual(result.indices, [1, 3, 5, 0])
            self.assertEqual(result.values, [5.0, 5.0, 5.0, 2.0])
            self.assertEqual(
                result.total_comparisons,
                result.local_comparisons + result.merge_comparisons,
            )
            self.assertGreaterEqual(result.total_comparisons, 0)
            for merge_round in result.merge_rounds:
                self.assertEqual(
                    sum(item["comparisons"] for item in merge_round["merges"]),
                    merge_round["comparisons"],
                )

    def test_random_topk_matches_full_sort_for_all_blocks(self) -> None:
        rng = np.random.default_rng(20261201)
        for vocab_size in (1, 2, 5, 11, 23):
            for k in (1, max(1, vocab_size // 2), vocab_size):
                values = np.round(rng.normal(size=vocab_size), 2).tolist()
                reference = reference_run(values, k, 0.9, 7, 11)
                for block_size in (1, 2, 3, 7, vocab_size, vocab_size + 4):
                    result = chunked_topk(values, k, block_size)
                    self.assertEqual(result.indices, reference.topk_indices)
                    self.assertEqual(result.values, reference.topk_values)

    def test_single_chunk_has_no_merge_comparisons(self) -> None:
        result = chunked_topk([1.0, 2.0, 3.0], 2, 99)
        self.assertEqual(result.merge_comparisons, 0)
        self.assertEqual(len(result.chunks), 1)
        self.assertEqual(result.merge_rounds, [])


class NucleusTests(unittest.TestCase):
    def test_stable_softmax_handles_extreme_logits(self) -> None:
        probabilities, max_logit = stable_softmax([1000.0, 999.0, -1000.0, 0.0])
        self.assertEqual(max_logit, 1000.0)
        self.assertTrue(np.all(np.isfinite(probabilities)))
        self.assertAlmostEqual(float(probabilities.sum()), 1.0, places=15)

    def test_tie_at_nucleus_boundary_is_deterministic(self) -> None:
        values = [0.0] * 8
        token_sets = []
        sampled_tokens = []
        for block_size in (1, 2, 3, 4, 8, 32):
            result = nucleus_sample(values, 0.5, 42, 3, block_size)
            self.assertEqual(result.tokens, [0, 1, 2, 3])
            self.assertEqual(result.cutoff_rank, 3)
            self.assertLessEqual(result.probability_sum_error, 1e-12)
            token_sets.append(result.tokens)
            sampled_tokens.append(result.sample_token)
        self.assertTrue(all(tokens == token_sets[0] for tokens in token_sets))
        self.assertTrue(all(token == sampled_tokens[0] for token in sampled_tokens))

    def test_p_one_selects_entire_vocabulary(self) -> None:
        values = [3.0, 2.0, 1.0, 0.0, -1.0]
        result = nucleus_sample(values, 1.0, 9, 0, 2)
        self.assertEqual(result.tokens, [0, 1, 2, 3, 4])
        self.assertLessEqual(result.probability_sum_error, 1e-15)

    def test_nucleus_and_sample_match_reference_across_blocks(self) -> None:
        values = [2.5, 1.0, 2.5, 0.5, -1.0, 3.0, 2.0, 1.0]
        reference = reference_run(values, 4, 0.85, 1234, 7)
        for block_size in (1, 2, 3, 5, 8):
            result = nucleus_sample(values, 0.85, 1234, 7, block_size)
            self.assertEqual(result.tokens, reference.candidate_tokens)
            self.assertEqual(result.sample_token, reference.sample_token)
            self.assertEqual(result.cutoff_rank, reference.cutoff_rank)
            self.assertTrue(
                np.allclose(
                    result.cumulative,
                    reference.cumulative,
                    rtol=1e-12,
                    atol=1e-12,
                )
            )


class PrecisionTests(unittest.TestCase):
    def test_bf16_round_to_nearest_even(self) -> None:
        values = [
            1.0,
            1.0001,
            1.001953125,
            1.00390625,
            1.005859375,
            -1.00390625,
            3.141592653589793,
        ]
        quantized = quantize_logits(values, "bf16").tolist()
        self.assertEqual(quantized[0], 1.0)
        self.assertEqual(quantized[1], 1.0)
        self.assertEqual(quantized[2], 1.0)
        self.assertEqual(quantized[3], 1.0)
        self.assertEqual(quantized[4], 1.0078125)
        self.assertEqual(quantized[5], -1.0)
        self.assertEqual(quantized[6], 3.140625)

    def test_fp16_rank_flip_and_sampling_change_are_reported(self) -> None:
        config, steps = load_inputs(ROOT / "configs" / "sample_config.json")
        report = execute(config, steps)
        step = next(item for item in report["steps"] if item["step_id"] == 9)
        low_precision = step["low_precision"]
        self.assertIsNotNone(low_precision)
        self.assertEqual(low_precision["topk_rank_change_count"], 2)
        self.assertTrue(low_precision["sample_token_changed"])
        self.assertTrue(low_precision["boundary_flips"])
        self.assertTrue(low_precision["quantized_reference_consistent"])


class ReportTests(unittest.TestCase):
    def test_sample_report_is_valid_and_reproducible(self) -> None:
        config, steps = load_inputs(ROOT / "configs" / "sample_config.json")
        first = execute(config, steps)
        second = execute(config, steps)
        self.assertTrue(first["validation"]["passed"])
        self.assertEqual(stable_json_text(first), stable_json_text(second))
        self.assertEqual(first["status"], "ok")
        for step in first["steps"]:
            self.assertTrue(step["comparison"]["passed"])
            self.assertLessEqual(
                step["nucleus"]["probability_sum_error"],
                config.tolerance,
            )
            self.assertEqual(len(step["topk"]["indices"]), config.k)
        for perf in first["performance_comparison"]["configs"]:
            self.assertTrue(perf["topk_matches_reference"])
            self.assertTrue(perf["topk_consistent_with_primary"])
            self.assertTrue(perf["sampling_consistent_with_primary"])
            self.assertTrue(perf["all_checks_passed"])

    def test_mismatch_produces_difference_details(self) -> None:
        from topk_nucleus.pipeline import _compare_kernel_to_reference

        kernel = run_kernel([1.0, 2.0, 3.0], 2, 0.8, 2, 5, 0)
        reference = reference_run([3.0, 2.0, 1.0], 2, 0.8, 2, 5)
        summary, differences = _compare_kernel_to_reference(kernel, reference, 1e-9)
        self.assertFalse(summary["passed"])
        self.assertTrue(differences)
        self.assertTrue(any(item["field"] == "topk.indices" for item in differences))

    def test_report_writer_is_byte_identical(self) -> None:
        from topk_nucleus.reporting import write_json

        config, steps = load_inputs(ROOT / "configs" / "sample_config.json")
        report = execute(config, steps)
        with tempfile.TemporaryDirectory() as temporary:
            first = write_json(Path(temporary) / "first.json", report)
            second = write_json(Path(temporary) / "second.json", report)
            self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_runtime_benchmark_contains_per_configuration_measurements(self) -> None:
        from topk_nucleus.benchmark import benchmark_runtime

        config, steps = load_inputs(ROOT / "configs" / "sample_config.json")
        result = benchmark_runtime(config, steps, repeats=1)
        self.assertEqual(len(result["measurements"]), len(config.block_sizes))
        for measurement in result["measurements"]:
            self.assertEqual(measurement["repeats"], 1)
            self.assertEqual(len(measurement["elapsed_ms"]), 1)
            self.assertTrue(measurement["topk_consistent_with_primary"])
            self.assertTrue(measurement["sampling_consistent_with_primary"])


class InputValidationTests(unittest.TestCase):
    def _base_config(self) -> dict[str, object]:
        return {
            "k": 2,
            "p": 0.9,
            "block_sizes": [1, 2],
            "seed": 1,
            "precision": "fp32",
            "tolerance": 1e-9,
        }

    def test_direct_validation_error_codes(self) -> None:
        config = parse_config(self._base_config())
        with self.assertRaises(OperatorError) as raised:
            from topk_nucleus.inputs import validate_config_against_data

            validate_config_against_data(config, parse_data([[1.0]]))
        self.assertEqual(raised.exception.code, "E_TOPK_K_OUT_OF_RANGE")
        self.assertEqual(raised.exception.location, "data.steps[0].logits")

        cases = [
            ("p", 0.0, "E_NUCLEUS_P_OUT_OF_RANGE"),
            ("p", 1.1, "E_NUCLEUS_P_OUT_OF_RANGE"),
            ("block_sizes", [0], "E_BLOCK_SIZE_INVALID"),
            ("block_sizes", [-2], "E_BLOCK_SIZE_INVALID"),
        ]
        for key, value, expected_code in cases:
            raw = self._base_config()
            raw[key] = value
            with self.subTest(key=key, value=value):
                with self.assertRaises(OperatorError) as raised:
                    parse_config(raw)
                self.assertEqual(raised.exception.code, expected_code)

    def test_nan_and_inf_are_rejected_with_precise_location(self) -> None:
        for token in ("NaN", "Infinity", "-Infinity"):
            raw = json.loads(f'[{{"logits": [1.0, {token}, 2.0]}}]')
            with self.subTest(token=token):
                with self.assertRaises(OperatorError) as raised:
                    parse_data(raw)
                self.assertEqual(raised.exception.code, "E_LOGITS_NON_FINITE")
                self.assertEqual(
                    raised.exception.location,
                    "data.steps[0].logits[1]",
                )

    def test_flat_logits_array_is_accepted_as_one_step(self) -> None:
        steps = parse_data([1.0, 2.0, 3.0])
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0].step_id, 0)
        self.assertEqual(steps[0].values, (1.0, 2.0, 3.0))


if __name__ == "__main__":
    unittest.main()
