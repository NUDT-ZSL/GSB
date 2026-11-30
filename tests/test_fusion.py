from __future__ import annotations

import tempfile
import unittest
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

from signlang_fusion import (
    BusinessError,
    ChunkSchedule,
    FusionConfig,
    fused_norm_activation,
    reference_norm_activation,
    unfused_norm_activation,
)
from signlang_fusion.classifier import (
    classification_probabilities,
    compare_classification,
)
from signlang_fusion.lowp import quantize_bf16
from signlang_fusion.serialization import canonical_json_bytes


class FusionCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        rng = np.random.default_rng(20261130)
        self.x = rng.standard_normal((3, 19, 31), dtype=np.float32)
        self.x[1, 7, :] = np.float32(0.0)
        self.gamma = (1.0 + 0.1 * rng.standard_normal(31)).astype(np.float32)
        self.beta = (0.05 * rng.standard_normal(31)).astype(np.float32)

    def test_chunk_size_is_bitwise_invariant(self) -> None:
        for norm_type in ("layernorm", "rmsnorm"):
            for precision in ("fp16", "bf16"):
                outputs = []
                for chunk_size in (1, 2, 3, 7, 8, 16, 31):
                    config = FusionConfig(
                        norm_type=norm_type,
                        activation="gelu",
                        precision=precision,
                        chunk_size=chunk_size,
                    )
                    result = fused_norm_activation(
                        self.x, self.gamma, self.beta, config
                    )
                    outputs.append(result.values_fp32)
                for candidate in outputs[1:]:
                    np.testing.assert_array_equal(candidate, outputs[0])

    def test_tail_chunk_and_fp32_reference_accuracy(self) -> None:
        for norm_type in ("layernorm", "rmsnorm"):
            for activation in ("gelu", "sigmoid"):
                for precision, tolerance in (("fp16", 0.05), ("bf16", 0.35)):
                    config = FusionConfig(
                        norm_type=norm_type,
                        activation=activation,
                        precision=precision,
                        chunk_size=7,
                    )
                    schedule = ChunkSchedule.for_tensor(self.x.shape, 7)
                    fused = fused_norm_activation(
                        self.x, self.gamma, self.beta, config, schedule
                    )
                    reference = reference_norm_activation(
                        self.x, self.gamma, self.beta, config
                    )
                    self.assertLessEqual(
                        float(np.max(np.abs(fused.values_fp32 - reference))),
                        tolerance,
                    )
                    self.assertEqual(fused.stats.chunk_count, 5)
                    self.assertEqual(fused.stats.chunk_size, 7)

    def test_shape_mismatch_is_rejected_before_launch(self) -> None:
        config = FusionConfig(chunk_size=8)
        schedule = ChunkSchedule(
            chunk_size=8,
            expected_shape=(3, 19, 32),
            expected_channels=32,
            chunk_count=4,
        )
        with self.assertRaises(BusinessError) as caught:
            fused_norm_activation(
                self.x, self.gamma, self.beta, config, schedule
            )
        self.assertEqual(caught.exception.code, "SLR-1002")

        bad_count = ChunkSchedule(
            chunk_size=8,
            expected_shape=self.x.shape,
            expected_channels=31,
            chunk_count=3,
        )
        with self.assertRaises(BusinessError) as caught:
            fused_norm_activation(
                self.x, self.gamma, self.beta, config, bad_count
            )
        self.assertEqual(caught.exception.code, "SLR-1002")

    def test_affine_mismatch_is_business_error(self) -> None:
        with self.assertRaises(BusinessError) as caught:
            fused_norm_activation(
                self.x,
                self.gamma[:-1],
                self.beta,
                FusionConfig(chunk_size=8),
            )
        self.assertEqual(caught.exception.code, "SLR-1004")

    def test_lenient_and_strict_nonfinite_policy(self) -> None:
        contaminated = self.x.copy()
        contaminated[0, 0, 0] = np.nan
        lenient = FusionConfig(chunk_size=8, anomaly_policy="lenient")
        result = fused_norm_activation(
            contaminated, self.gamma, self.beta, lenient
        )
        self.assertTrue(np.all(np.isfinite(result.values_fp32)))
        kinds = result.stats.summary()["affected_kind_counts"]
        self.assertEqual(kinds["nonfinite_input"], 1)

        strict = FusionConfig(chunk_size=8, anomaly_policy="strict")
        with self.assertRaises(BusinessError) as caught:
            fused_norm_activation(
                contaminated, self.gamma, self.beta, strict
            )
        self.assertEqual(caught.exception.code, "SLR-3001")

    def test_strict_degenerate_row_policy(self) -> None:
        zero = np.ones((1, 3, 8), dtype=np.float32)
        zero[0, 1, :] = 0.0
        gamma = np.ones(8, dtype=np.float32)
        beta = np.zeros(8, dtype=np.float32)
        config = FusionConfig(chunk_size=4, anomaly_policy="strict")
        with self.assertRaises(BusinessError) as caught:
            fused_norm_activation(zero, gamma, beta, config)
        self.assertEqual(caught.exception.code, "SLR-3002")

        lenient = FusionConfig(chunk_size=4, anomaly_policy="lenient")
        result = fused_norm_activation(zero, gamma, beta, lenient)
        self.assertTrue(np.all(np.isfinite(result.values_fp32)))
        kinds = result.stats.summary()["affected_kind_counts"]
        self.assertGreaterEqual(kinds["all_zero_row"], 1)

    def test_rms_divisor_floor_and_saturation_protection(self) -> None:
        ones = np.ones((1, 2, 8), dtype=np.float32)
        gamma = np.full(8, 1.0e9, dtype=np.float32)
        beta = np.zeros(8, dtype=np.float32)
        config = FusionConfig(
            norm_type="rmsnorm",
            activation="gelu",
            precision="fp16",
            chunk_size=4,
            rms_divisor_floor=1.0e-3,
            clamp_min=-60000.0,
            clamp_max=60000.0,
        )
        result = fused_norm_activation(ones, gamma, beta, config)
        self.assertTrue(np.all(np.isfinite(result.values_fp32)))
        self.assertGreater(result.clamp_hits, 0)
        self.assertLessEqual(
            float(np.max(np.abs(result.values_fp32))),
            float(np.finfo(np.float16).max),
        )

    def test_memory_count_is_lower_for_fused(self) -> None:
        config = FusionConfig(chunk_size=8, precision="fp16")
        fused = fused_norm_activation(
            self.x, self.gamma, self.beta, config
        )
        unfused = unfused_norm_activation(
            self.x, self.gamma, self.beta, config
        )
        self.assertLess(fused.total_transfer_bytes, unfused.total_transfer_bytes)
        self.assertEqual(
            unfused.total_transfer_bytes - fused.total_transfer_bytes,
            2 * self.x.size * config.element_bytes,
        )
        self.assertEqual(fused.intermediate_write_bytes, 0)
        self.assertEqual(fused.intermediate_read_bytes, 0)

    def test_bf16_round_to_nearest_even(self) -> None:
        values = np.array(
            [1.0, 1.0 + 2.0**-8, 1.0 + 2.0**-9, -0.0],
            dtype=np.float32,
        )
        rounded = quantize_bf16(values)
        self.assertEqual(float(rounded[0]), 1.0)
        self.assertEqual(float(rounded[1]), 1.0)
        self.assertEqual(float(rounded[2]), 1.0)
        self.assertEqual(float(rounded[3]), 0.0)
        bits = rounded.view(np.uint32)
        self.assertTrue(np.all((bits & np.uint32(0xFFFF)) == 0))

    def test_classifier_agreement_and_probability_bias(self) -> None:
        rng = np.random.default_rng(7)
        weight = rng.normal(0.0, 0.1, (31, 5)).astype(np.float32)
        bias = rng.normal(0.0, 0.01, 5).astype(np.float32)
        labels = np.array([0, 1, 2], dtype=np.int64)
        first = classification_probabilities(self.x, weight, bias)
        second = classification_probabilities(self.x, weight, bias)
        comparison = compare_classification(first, second, labels)
        self.assertEqual(comparison["agreement_rate"], 1.0)
        self.assertEqual(comparison["max_probability_deviation"], 0.0)

    def test_canonical_json_is_byte_stable(self) -> None:
        left = {"b": 2.0, "a": [1.0, True], "c": {"z": 3.0, "y": 4.0}}
        right = {"c": {"y": 4.0, "z": 3.0}, "a": [1.0, True], "b": 2.0}
        self.assertEqual(canonical_json_bytes(left), canonical_json_bytes(right))


class DataPipelineSmokeTests(unittest.TestCase):
    def test_sample_roundtrip_is_deterministic(self) -> None:
        from signlang_fusion.data import generate_samples, load_layer, load_manifest

        with tempfile.TemporaryDirectory() as temp_dir:
            manifest_a = generate_samples(temp_dir, seed=1234)
            manifest_b = generate_samples(temp_dir, seed=1234)
            self.assertEqual(
                canonical_json_bytes(manifest_a),
                canonical_json_bytes(manifest_b),
            )
            entry = load_manifest(temp_dir)["layers"][0]
            loaded = load_layer(temp_dir, entry)
            self.assertEqual(loaded["x"].shape, tuple(entry["shape"]))
            self.assertTrue(np.all(np.isfinite(loaded["x"])))

    def test_demo_reuses_byte_identical_reports(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            command = [
                sys.executable,
                str(repo_root / "demo.py"),
                "--data-dir",
                str(temp / "data"),
                "--reports-dir",
                str(temp / "reports"),
                "--seed",
                "314159",
                "--warmup-runs",
                "0",
                "--repeat-runs",
                "1",
                "--json",
            ]
            first = subprocess.run(
                command,
                cwd=repo_root,
                check=True,
                capture_output=True,
                text=True,
            )
            first_payload = json.loads(first.stdout)
            self.assertEqual(first_payload["status"], "generated")
            config_dir = Path(first_payload["reports"]["error_report.json"]).parent
            first_bytes = {
                path.name: path.read_bytes() for path in sorted(config_dir.glob("*.json"))
            }

            second = subprocess.run(
                command,
                cwd=repo_root,
                check=True,
                capture_output=True,
                text=True,
            )
            second_payload = json.loads(second.stdout)
            self.assertEqual(
                second_payload["status"], "reused_identical_reports"
            )
            second_bytes = {
                path.name: path.read_bytes() for path in sorted(config_dir.glob("*.json"))
            }
            self.assertEqual(first_bytes, second_bytes)


if __name__ == "__main__":
    unittest.main()
