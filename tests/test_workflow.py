from __future__ import annotations

import json
import unittest
from pathlib import Path

import numpy as np

from firmware_guard.checkpoint import load_checkpoint
from firmware_guard.data import build_dataset
from firmware_guard.model import params_hash


ROOT = Path(__file__).resolve().parents[1]


class DeterministicDataTest(unittest.TestCase):
    def test_repeated_build_has_identical_splits_and_counts(self) -> None:
        config = json.loads((ROOT / "configs/knowledge_keep.json").read_text(encoding="utf-8"))
        first = build_dataset(config)
        second = build_dataset(config)
        self.assertEqual(first.fingerprint, second.fingerprint)
        self.assertEqual(first.old_counts, second.old_counts)
        self.assertEqual(first.old_train_counts, second.old_train_counts)
        self.assertEqual(first.old_eval_counts, second.old_eval_counts)
        self.assertEqual(first.new_counts, second.new_counts)
        self.assertEqual(first.new_train_counts, second.new_train_counts)
        self.assertEqual(first.new_eval_counts, second.new_eval_counts)
        np.testing.assert_array_equal(first.old_train_indices, second.old_train_indices)
        np.testing.assert_array_equal(first.old_eval_indices, second.old_eval_indices)
        np.testing.assert_array_equal(first.new_train_indices, second.new_train_indices)
        np.testing.assert_array_equal(first.new_eval_indices, second.new_eval_indices)


class CheckpointWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.checkpoint_path = ROOT / "artifacts/checkpoints/v1/checkpoint.npz"
        if not cls.checkpoint_path.exists():
            raise unittest.SkipTest("run train.py --version v1 before checkpoint tests")
        cls.checkpoint = load_checkpoint(cls.checkpoint_path)
        cls.report = json.loads(
            (ROOT / "artifacts/checkpoints/v1/report.json").read_text(encoding="utf-8")
        )

    def test_required_checkpoint_payload_exists(self) -> None:
        for key in ("old_params", "updated_params", "baseline_params", "fisher", "histories"):
            self.assertIn(key, self.checkpoint)
        self.assertEqual(self.checkpoint["fingerprint"], self.report["dataset"]["fingerprint"])

    def test_both_updates_start_from_identical_old_params(self) -> None:
        baseline_start = self.report["training"]["baseline_metadata"]["start_params_hash"]
        updated_start = self.report["training"]["updated_metadata"]["start_params_hash"]
        self.assertEqual(baseline_start, updated_start)
        self.assertEqual(
            self.report["model"]["old_params_hash"],
            params_hash(self.checkpoint["old_params"]),
        )

    def test_ewc_penalty_is_monotonic(self) -> None:
        penalty = [
            float(record["ewc_penalty"])
            for record in self.checkpoint["histories"]["updated"]
        ]
        self.assertTrue(
            all(
                penalty[index] >= penalty[index + 1] - 1e-12
                for index in range(len(penalty) - 1)
            )
        )

    def test_acceptance_metrics(self) -> None:
        self.assertTrue(self.report["acceptance"]["all_acceptance_checks_passed"])
        self.assertGreater(
            self.report["new_mode_validation"]["overall_updated_accuracy"],
            self.report["new_mode_validation"]["overall_baseline_accuracy"],
        )
        self.assertGreaterEqual(
            self.report["old_knowledge_evaluation"]["overall_retention_rate"],
            0.95,
        )


if __name__ == "__main__":
    unittest.main()
