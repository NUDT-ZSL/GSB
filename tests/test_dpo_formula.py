from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from dpo_training.data import PreferenceSample, split_preferences
from dpo_training.dpo import (
    compute_dpo_terms,
    dpo_gradient_for_pair,
    stable_sigmoid,
)
from dpo_training.model import (
    BigramLanguageModel,
    load_checkpoint,
    save_checkpoint,
)
from dpo_training.reference_dpo import check_pairs, recompute_dpo


class DPOFormulaTests(unittest.TestCase):
    def setUp(self) -> None:
        rng = np.random.default_rng(7001)
        self.vocab = ("a", "b", "c", "d")
        self.weights = rng.normal(0.0, 0.8, size=(5, 4))
        self.reference_weights = rng.normal(0.0, 0.8, size=(5, 4))
        self.policy = BigramLanguageModel(self.vocab, self.weights.copy())
        self.reference = BigramLanguageModel(self.vocab, self.reference_weights.copy())
        self.sample = PreferenceSample(
            sample_id="pair-test",
            context_id="context-test",
            chosen_text="chosen",
            rejected_text="rejected",
            chosen_tokens=self.policy.token_ids(["a", "c"]),
            rejected_tokens=self.policy.token_ids(["b", "d"]),
        )

    def _terms(self, model: BigramLanguageModel, temperature: float = 0.7):
        policy_chosen = model.sequence_logprob(self.sample.chosen_tokens)
        policy_rejected = model.sequence_logprob(self.sample.rejected_tokens)
        reference_chosen = self.reference.sequence_logprob(self.sample.chosen_tokens)
        reference_rejected = self.reference.sequence_logprob(self.sample.rejected_tokens)
        return compute_dpo_terms(
            policy_chosen,
            policy_rejected,
            reference_chosen,
            reference_rejected,
            temperature,
        )

    def test_main_and_independent_formulas_match(self) -> None:
        terms = self._terms(self.policy)
        independent = recompute_dpo(
            terms.policy_chosen_logp,
            terms.policy_rejected_logp,
            terms.reference_chosen_logp,
            terms.reference_rejected_logp,
            0.7,
        )
        self.assertAlmostEqual(terms.chosen_reward, independent.chosen_reward, places=12)
        self.assertAlmostEqual(terms.rejected_reward, independent.rejected_reward, places=12)
        self.assertAlmostEqual(terms.reward_margin, independent.reward_margin, places=12)
        self.assertAlmostEqual(terms.loss, independent.loss, places=12)
        self.assertEqual(
            terms.reward_margin,
            terms.chosen_reward - terms.rejected_reward,
        )

    def test_reference_softplus_handles_extreme_margins(self) -> None:
        positive = recompute_dpo(-1.0, -2.0, -1.0, -100.0, 1.0)
        negative = recompute_dpo(-100.0, -2.0, -1.0, -1.0, 1.0)
        self.assertTrue(np.isfinite(positive.loss))
        self.assertTrue(np.isfinite(negative.loss))
        self.assertGreater(negative.loss, 0.0)

    def test_analytic_gradient_matches_finite_difference(self) -> None:
        terms = self._terms(self.policy)
        analytic = dpo_gradient_for_pair(
            self.policy, self.sample, terms, temperature=0.7
        )
        numeric = np.zeros_like(self.weights)
        epsilon = 1e-6
        for row in range(self.weights.shape[0]):
            for column in range(self.weights.shape[1]):
                plus = self.weights.copy()
                minus = self.weights.copy()
                plus[row, column] += epsilon
                minus[row, column] -= epsilon
                plus_model = BigramLanguageModel(self.vocab, plus)
                minus_model = BigramLanguageModel(self.vocab, minus)
                numeric[row, column] = (
                    self._terms(plus_model).loss - self._terms(minus_model).loss
                ) / (2.0 * epsilon)
        self.assertLess(float(np.max(np.abs(analytic - numeric))), 1e-7)

    def test_sigmoid_is_stable_for_large_values(self) -> None:
        self.assertEqual(stable_sigmoid(1000.0), 1.0)
        self.assertEqual(stable_sigmoid(-1000.0), 0.0)

    def test_independent_checker_flags_specific_sample(self) -> None:
        terms = self._terms(self.policy)
        correct = recompute_dpo(
            terms.policy_chosen_logp,
            terms.policy_rejected_logp,
            terms.reference_chosen_logp,
            terms.reference_rejected_logp,
            0.7,
        )
        good_record = {
            "sample_id": "pair-good",
            "policy_chosen_logp": terms.policy_chosen_logp,
            "policy_rejected_logp": terms.policy_rejected_logp,
            "reference_chosen_logp": terms.reference_chosen_logp,
            "reference_rejected_logp": terms.reference_rejected_logp,
            "loss": correct.loss,
            "reward_margin": correct.reward_margin,
            "chosen_reward": correct.chosen_reward,
            "rejected_reward": correct.rejected_reward,
        }
        bad_record = dict(good_record, sample_id="pair-bad", loss=correct.loss + 0.01)
        result = check_pairs([good_record, bad_record], 0.7, 1e-10)
        self.assertFalse(result["numerically_consistent"])
        self.assertEqual(result["mismatched_sample_ids"], ["pair-bad"])
        self.assertGreater(result["max_abs_loss_error"], 1e-10)

    def test_split_is_reproducible(self) -> None:
        samples = [
            PreferenceSample(
                sample_id=f"pair-{index}",
                context_id="context",
                chosen_text="chosen",
                rejected_text="rejected",
                chosen_tokens=(0, 1),
                rejected_tokens=(2, 3),
            )
            for index in range(20)
        ]
        first = split_preferences(samples, seed=123, holdout_ratio=0.25)
        second = split_preferences(samples, seed=123, holdout_ratio=0.25)
        self.assertEqual([item.sample_id for item in first[0]], [item.sample_id for item in second[0]])
        self.assertEqual([item.sample_id for item in first[1]], [item.sample_id for item in second[1]])

    def test_checkpoint_round_trip_records_reproducibility_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.npz"
            save_checkpoint(
                path,
                self.policy,
                epochs=10,
                completed_epochs=4,
                learning_rate=0.2,
                temperature=0.5,
                seed=42,
                status="completed",
            )
            loaded, metadata = load_checkpoint(path)
            self.assertEqual(loaded.checksum(), self.policy.checksum())
            self.assertEqual(metadata["epochs"], 10)
            self.assertEqual(metadata["completed_epochs"], 4)
            self.assertEqual(metadata["learning_rate"], 0.2)
            self.assertEqual(metadata["temperature"], 0.5)
            self.assertEqual(metadata["seed"], 42)


if __name__ == "__main__":
    unittest.main()
