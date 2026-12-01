from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from sft_quant.config import (
    QuantizationConfig,
    load_compression_levels,
)
from sft_quant.model import (
    initialize_parameters,
    loss_and_gradients,
)
from sft_quant.quantization import quantize_dequantize, state_bytes
from sft_quant.reporting import choose_recommendation
from sft_quant.samples import build_batch_plan, load_sample_directory


PROJECT_ROOT = Path(__file__).resolve().parent.parent


class SampleValidationTests(unittest.TestCase):
    def test_rejects_missing_label_and_nonpositive_step(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "valid.json").write_text(
                json.dumps(
                    {
                        "sample_id": "ok",
                        "length": 2,
                        "steps": [
                            {
                                "step_id": 1,
                                "text": "打开设备",
                                "omission_label": 0,
                            },
                            {
                                "step_id": 2,
                                "text": "检查电源",
                                "omission_label": 1,
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (directory / "missing.json").write_text(
                json.dumps(
                    {
                        "sample_id": "missing",
                        "length": 1,
                        "steps": [{"step_id": 1, "text": "打开设备"}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (directory / "bad-step.json").write_text(
                json.dumps(
                    {
                        "sample_id": "bad-step",
                        "length": 1,
                        "steps": [
                            {
                                "step_id": 0,
                                "text": "打开设备",
                                "omission_label": 0,
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            result = load_sample_directory(directory, "train")
            self.assertEqual([sample.sample_id for sample in result.accepted], ["ok"])
            reasons = {
                item.sample_id: item.reason_codes for item in result.rejected
            }
            self.assertEqual(
                reasons["missing"], ("MISSING_OMISSION_LABEL",)
            )
            self.assertEqual(
                reasons["bad-step"], ("NONPOSITIVE_STEP_ID",)
            )

    def test_batch_plan_is_reproducible_and_shared(self) -> None:
        samples = load_sample_directory(
            PROJECT_ROOT / "data" / "samples" / "train", "train"
        ).accepted
        first = build_batch_plan(
            samples, seed=17, batch_size=3, epochs=2, drop_last=False
        )
        second = build_batch_plan(
            samples, seed=17, batch_size=3, epochs=2, drop_last=False
        )
        third = build_batch_plan(
            samples, seed=18, batch_size=3, epochs=2, drop_last=False
        )
        self.assertEqual(first.canonical(), second.canonical())
        self.assertNotEqual(first.digest, third.digest)


class QuantizationTests(unittest.TestCase):
    def test_block_tail_is_quantized_separately(self) -> None:
        values = np.arange(1.0, 12.0)
        result = quantize_dequantize(values, bits=4, block_size=5)
        self.assertEqual(result.block_tails, (5, 5, 1))
        self.assertEqual(len(result.block_scales), 3)
        self.assertEqual(result.values.shape, values.shape)
        self.assertLess(float(np.max(np.abs(result.values - values))), 0.75)
        self.assertEqual(
            result.storage_bytes, result.integer_bytes + result.scale_bytes
        )

    def test_variance_nonzero_guard_avoids_zero_denominator(self) -> None:
        values = np.asarray([1e-6, 1e-3, 8e-4, 2e-5])
        result = quantize_dequantize(
            values, bits=8, block_size=4, preserve_nonzero=True
        )
        positive_source = values > 0
        self.assertTrue(np.all(result.values[positive_source] > 0))

    def test_state_bytes_count_tail_metadata(self) -> None:
        shapes = (("a", (10,)), ("b", (3, 3)))
        used = state_bytes(shapes, bits=8, block_size=8)
        self.assertEqual(used["numel"], 19)
        self.assertEqual(used["num_blocks"], 4)
        self.assertGreater(used["scale_bytes"], 0)

    def test_out_of_range_level_reports_e_level(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            level_file = Path(temporary) / "levels.json"
            level_file.write_text(
                json.dumps(
                    {
                        "levels": [
                            {
                                "id": "too-wide",
                                "momentum_bits": 16,
                                "variance_bits": 8,
                            },
                            {
                                "id": "odd",
                                "momentum_bits": 4.5,
                                "variance_bits": 8,
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            config = QuantizationConfig(
                block_size=8,
                min_bits=2,
                max_bits=8,
                error_threshold=0.1,
                levels_file=level_file,
            )
            valid, invalid = load_compression_levels(config)
            self.assertEqual(valid, [])
            self.assertEqual(
                [item.reason for item in invalid],
                ["BITS_OUT_OF_RANGE", "INVALID_BITS"],
            )


class ModelGradientTests(unittest.TestCase):
    def test_gradient_matches_finite_difference(self) -> None:
        config = load_config_model()
        parameters, layout, _ = initialize_parameters(config, 7)
        rng = np.random.default_rng(9)
        features = rng.normal(size=(6, config.input_dim))
        labels = rng.integers(0, 2, size=6).astype(np.float64)
        _, _, gradients = loss_and_gradients(
            parameters, layout, features, labels
        )
        name = layout.layer_parameter_names[0][0]
        index = (0, 0)
        original = float(parameters[name][index])
        epsilon = 1e-6
        parameters[name][index] = original + epsilon
        plus, _, _ = loss_and_gradients(parameters, layout, features, labels)
        parameters[name][index] = original - epsilon
        minus, _, _ = loss_and_gradients(parameters, layout, features, labels)
        parameters[name][index] = original
        numerical = (plus - minus) / (2 * epsilon)
        self.assertAlmostEqual(numerical, float(gradients[name][index]), places=7)


def load_config_model():
    from sft_quant.config import ModelConfig

    return ModelConfig(input_dim=5, hidden_dim=4, num_layers=2, init_scale=0.5)


class RecommendationTests(unittest.TestCase):
    def test_no_fit_keeps_all_rows(self) -> None:
        comparison = {
            "levels": [
                {
                    "level_id": "q4",
                    "status": "MEASURED",
                    "qualified": False,
                    "total_state_bytes": 100,
                    "max_layer_accumulated_error_norm": 2.0,
                },
                {
                    "level_id": "q8",
                    "status": "MEASURED",
                    "qualified": False,
                    "total_state_bytes": 180,
                    "max_layer_accumulated_error_norm": 1.5,
                },
            ]
        }
        recommendation = choose_recommendation(comparison)
        self.assertEqual(recommendation["code"], "E_NOFIT")
        self.assertIsNone(recommendation["recommended_level"])
        self.assertEqual(len(recommendation["candidates"]), 2)


if __name__ == "__main__":
    unittest.main()
