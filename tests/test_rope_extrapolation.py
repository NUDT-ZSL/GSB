"""Unit tests for the NumPy RoPE extrapolation evidence kernel."""

from __future__ import annotations

import math
import unittest

import numpy as np

from rope_extrapolation import (
    RopeConfig,
    RopeConfigError,
    build_literature_vocabulary,
    causal_lm_loss,
    check_block_invariance,
    compute_rope_angles,
    detect_degradation_knee,
    generate_literature_corpus,
    independent_reference_angles,
    short_preservation_check,
    TrainRunResult,
    verify_reference,
)
from rope_extrapolation.config import (
    pair_frequency_bases,
    scaled_base,
)
from rope_extrapolation.model import MiniTransformer, ModelConfig


def tiny_config() -> RopeConfig:
    return RopeConfig(
        original_train_length=8,
        target_context_length=32,
        scaling_factor=2.0,
        head_dim=8,
        channel_group_size=2,
        protected_group_count=2,
        base=10000.0,
    )


class ConfigTests(unittest.TestCase):
    def test_validation_reports_field(self) -> None:
        with self.assertRaises(RopeConfigError) as caught:
            RopeConfig(
                original_train_length=8,
                target_context_length=4,
                scaling_factor=1.0,
                head_dim=8,
                channel_group_size=2,
                protected_group_count=2,
            )
        self.assertEqual(caught.exception.code, "E_ROPE_CFG")
        self.assertEqual(caught.exception.field, "target_context_length")

        with self.assertRaises(RopeConfigError) as caught:
            RopeConfig(
                original_train_length=8,
                target_context_length=32,
                scaling_factor=0.0,
                head_dim=8,
                channel_group_size=2,
                protected_group_count=2,
            )
        self.assertEqual(caught.exception.field, "scaling_factor")

        with self.assertRaises(RopeConfigError) as caught:
            RopeConfig(
                original_train_length=8,
                target_context_length=32,
                scaling_factor=1.0,
                head_dim=10,
                channel_group_size=3,
                protected_group_count=2,
            )
        self.assertEqual(caught.exception.field, "channel_group_size")

    def test_formula_and_group_protection(self) -> None:
        config = tiny_config()
        expected = 10000.0 * (2.0 * 32.0 / 8.0) ** (8.0 / 6.0)
        self.assertAlmostEqual(scaled_base(config), expected, places=10)
        bases = pair_frequency_bases(config)
        self.assertEqual(bases.tolist()[:2], [10000.0, 10000.0])
        self.assertTrue(np.allclose(bases[2:], expected))


class AngleTests(unittest.TestCase):
    def test_short_angles_are_bit_exact(self) -> None:
        config = tiny_config()
        scaled = compute_rope_angles(config, 2, 2, mode="scaled")
        baseline = compute_rope_angles(config, 2, 2, mode="baseline")
        self.assertTrue(np.array_equal(scaled[:, :, :8, :], baseline[:, :, :8, :]))
        self.assertGreater(float(np.max(np.abs(scaled[:, :, 8:, :] - baseline[:, :, 8:, :]))), 0.0)

    def test_independent_reference_calculator(self) -> None:
        config = tiny_config()
        vectorized = compute_rope_angles(config, 2, 2, mode="scaled")
        reference = independent_reference_angles(config, 2, 2)
        self.assertLess(float(np.max(np.abs(vectorized - reference))), 1e-12)
        result = verify_reference(config, 2, 2)
        self.assertTrue(result["ok"])

    def test_reference_scalar_formula_for_long_position(self) -> None:
        config = tiny_config()
        position = 20
        pair = 3
        angle = independent_reference_angles(
            config, 1, 1, positions=[position]
        )[0, 0, 0, pair]
        expected_base = scaled_base(config)
        expected = position * expected_base ** (-2.0 * pair / 8.0)
        self.assertAlmostEqual(float(angle), expected, places=12)


class CorpusTests(unittest.TestCase):
    def test_deterministic_regeneration_and_bands(self) -> None:
        vocabulary = build_literature_vocabulary(("地理", "人物"))
        first = generate_literature_corpus(
            vocabulary, 8, 32, seed=71, domains=("地理", "人物"),
            train_samples_per_domain=1,
            validation_samples_per_domain=1,
        )
        second = generate_literature_corpus(
            vocabulary, 8, 32, seed=71, domains=("地理", "人物"),
            train_samples_per_domain=1,
            validation_samples_per_domain=1,
        )
        self.assertTrue(
            all(a.tokens == b.tokens for a, b in zip(first.sequences, second.sequences))
        )
        self.assertLessEqual(first.band_lengths["short"], 8)
        self.assertGreater(first.band_lengths["medium"], 8)
        self.assertLessEqual(first.band_lengths["medium"], 16)
        self.assertGreater(first.band_lengths["long"], 16)
        self.assertLessEqual(first.band_lengths["long"], 32)
        for sequence in first.sequences:
            self.assertEqual(len(sequence.tokens), sequence.length)
            self.assertEqual(sequence.tokens[1], vocabulary.domain_token_ids[sequence.domain])


class ModelTests(unittest.TestCase):
    def test_blocked_attention_matches_full_pipeline(self) -> None:
        config = tiny_config()
        model_config = ModelConfig(
            vocab_size=build_literature_vocabulary(("地理",)).size,
            n_layers=1,
            n_heads=2,
            head_dim=8,
            d_model=16,
            mlp_dim=24,
            seed=9,
        )
        model = MiniTransformer(model_config)
        tokens = np.array([[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]])
        angles = compute_rope_angles(config, 1, 2, positions=np.arange(12))
        result = check_block_invariance(
            model,
            tokens,
            angles,
            block_size=3,
            head_chunk_size=2,
            tolerance=1e-12,
        )
        self.assertTrue(result["ok"])
        self.assertLess(result["max_abs_difference"], 1e-12)

    def test_gradients_match_finite_difference(self) -> None:
        config = tiny_config()
        vocabulary = build_literature_vocabulary(("地理",))
        model_config = ModelConfig(
            vocab_size=vocabulary.size,
            n_layers=1,
            n_heads=2,
            head_dim=8,
            d_model=16,
            mlp_dim=24,
            seed=5,
        )
        model = MiniTransformer(model_config)
        tokens = np.array(
            [[vocabulary.bos_id, vocabulary.domain_token_ids["地理"], 5, 6, 7, 8, 9]]
        )
        angles = compute_rope_angles(config, 1, 2, positions=np.arange(7))
        loss, gradients = model.loss_and_gradients(tokens, angles)
        self.assertTrue(math.isfinite(loss))
        epsilon = 1e-6
        checked = 0
        for key in ("L0.Wq", "L0.Wk", "L0.Wv", "L0.Wo", "L0.W1", "L0.W2", "Wout"):
            parameter = model.params[key].reshape(-1)
            analytic = gradients[key].reshape(-1)
            for index in np.linspace(0, parameter.size - 1, 3, dtype=int):
                original = float(parameter[index])
                parameter[index] = original + epsilon
                plus, _ = causal_lm_loss(model.forward(tokens[0:1], angles), tokens)
                parameter[index] = original - epsilon
                minus, _ = causal_lm_loss(model.forward(tokens[0:1], angles), tokens)
                parameter[index] = original
                finite_difference = (plus - minus) / (2.0 * epsilon)
                self.assertLess(
                    abs(finite_difference - float(analytic[index])),
                    2e-6,
                )
                checked += 1
        self.assertGreater(checked, 0)


class AnalysisTests(unittest.TestCase):
    def test_knee_uses_adjacent_band_threshold(self) -> None:
        result = detect_degradation_knee(
            {"short": 10.0, "medium": 13.0, "long": 16.0},
            increase_threshold=0.25,
        )
        self.assertTrue(result["degradation_detected"])
        self.assertEqual(result["knee"]["position"], "medium")
        self.assertEqual(result["knee"]["between"], ["short", "medium"])
        self.assertAlmostEqual(result["knee"]["relative_increase"], 0.3)

        result = detect_degradation_knee(
            {"short": 10.0, "medium": 9.5, "long": 14.0},
            increase_threshold=0.25,
        )
        self.assertEqual(result["knee"]["position"], "long")
        self.assertAlmostEqual(result["knee"]["relative_increase"], 14.0 / 9.5 - 1.0)

    def test_short_preservation_reports_error_code(self) -> None:
        config = tiny_config()
        model_config = ModelConfig(
            vocab_size=build_literature_vocabulary(("地理",)).size,
            n_layers=2,
            n_heads=2,
            head_dim=8,
            d_model=16,
            mlp_dim=24,
            seed=11,
        )
        model = MiniTransformer(model_config)
        angles = compute_rope_angles(config, 2, 2, mode="scaled")
        baseline = TrainRunResult(
            run_name="baseline",
            model=model,
            angles=angles,
            steps=1,
            evaluation={"by_length": {"short": {"perplexity": 10.0}}},
        )
        candidate = TrainRunResult(
            run_name="candidate",
            model=model.clone(),
            angles=angles,
            steps=1,
            evaluation={"by_length": {"short": {"perplexity": 11.0}}},
        )
        result = short_preservation_check(
            candidate_name="candidate",
            candidate_run=candidate,
            baseline_run=baseline,
            config=config,
            short_ppl_tolerance=1e-3,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "E_ROPE_SHORT")
        self.assertEqual(result["field"], "short_ppl")


if __name__ == "__main__":
    unittest.main()
