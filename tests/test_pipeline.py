from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from dpo_training.config import load_config
from dpo_training.errors import BusinessError
from dpo_training.model import load_checkpoint
from dpo_training.pipeline import run_training
from scripts.generate_fixtures import generate


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        generate(self.root / "sample", self.root / "config.json", 998877, 16)
        self.config_path = self.root / "config.json"
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        config["output_dir"] = "run"
        config["epochs"] = 24
        self.config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_complete_pipeline_and_artifacts(self) -> None:
        config = load_config(self.config_path)
        result = run_training(config)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.status, "completed")
        report = result.report

        self.assertTrue(report["model"]["reference_frozen"])
        self.assertEqual(
            report["model"]["reference_checksum_before"],
            report["model"]["reference_checksum_after"],
        )
        self.assertTrue(report["reference_check"]["numerically_consistent"])
        self.assertEqual(report["reference_check"]["mismatched_sample_ids"], [])
        self.assertEqual(len(report["alignment"]["split_statistics"]["holdout"]["policy_reward_margins"]), 4)
        self.assertGreater(
            report["alignment"]["holdout_accuracy_after"],
            report["alignment"]["holdout_accuracy_before"],
        )
        self.assertIn("alignment_insufficient", report["alignment"])
        self.assertIn("quantiles", report["alignment"]["reward_interval_summary"])
        self.assertTrue(report["checkpoint"]["reload_verified"])
        self.assertGreaterEqual(len(report["training"]["epoch_history"]), 1)
        self.assertIn("average_loss", report["training"]["epoch_history"][0])
        self.assertIn("gradient_norm", report["training"]["epoch_history"][0])

        loaded, metadata = load_checkpoint(result.checkpoint_path)
        self.assertEqual(metadata["epochs"], 24)
        self.assertEqual(metadata["completed_epochs"], 24)
        self.assertEqual(metadata["learning_rate"], config.learning_rate)
        self.assertEqual(metadata["temperature"], config.temperature)
        self.assertEqual(metadata["seed"], config.seed)
        self.assertEqual(loaded.checksum(), report["model"]["policy_checksum_after"])

        with config.training_records_path.open(encoding="utf-8") as handle:
            first_record = json.loads(handle.readline())
        self.assertEqual(first_record["record_type"], "pair")
        for key in (
            "policy_chosen_logp",
            "policy_rejected_logp",
            "reference_chosen_logp",
            "reference_rejected_logp",
            "chosen_reward",
            "rejected_reward",
            "reward_margin",
            "loss",
        ):
            self.assertIn(key, first_record)

    def test_missing_config_uses_business_error_code(self) -> None:
        with self.assertRaises(BusinessError) as caught:
            load_config(self.root / "does-not-exist.json")
        self.assertEqual(caught.exception.code, "E1001")
        self.assertEqual(caught.exception.exit_code, 101)

    def test_missing_field_uses_business_error_code(self) -> None:
        incomplete = self.root / "incomplete.json"
        incomplete.write_text(json.dumps({"seed": 1}), encoding="utf-8")
        with self.assertRaises(BusinessError) as caught:
            load_config(incomplete)
        self.assertEqual(caught.exception.code, "E1002")

    def test_missing_referenced_file_uses_business_error_code(self) -> None:
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        config["policy_model_path"] = "sample/missing-policy.npz"
        config["output_dir"] = "missing-file-run"
        self.config_path.write_text(json.dumps(config), encoding="utf-8")
        with self.assertRaises(BusinessError) as caught:
            run_training(load_config(self.config_path))
        self.assertEqual(caught.exception.code, "E1003")

    def test_non_finite_training_keeps_last_valid_checkpoint(self) -> None:
        config_data = json.loads(self.config_path.read_text(encoding="utf-8"))
        config_data["learning_rate"] = 1e308
        config_data["output_dir"] = "non-finite-run"
        self.config_path.write_text(json.dumps(config_data), encoding="utf-8")
        result = run_training(load_config(self.config_path))
        self.assertEqual(result.exit_code, 201)
        self.assertEqual(result.status, "terminated_non_finite")
        self.assertEqual(result.report["training"]["epochs_completed"], 0)
        self.assertEqual(result.report["business_error"]["code"], "E2001")
        self.assertTrue(result.checkpoint_path.is_file())
        self.assertTrue((result.checkpoint_path.parent / "checkpoint_last_valid.npz").is_file())
        loaded, metadata = load_checkpoint(result.checkpoint_path)
        self.assertEqual(metadata["completed_epochs"], 0)
        self.assertIn("terminated_non_finite", metadata["status"])
        self.assertEqual(
            loaded.checksum(), result.report["model"]["policy_checksum_after"]
        )

    def test_insufficient_holdout_accuracy_is_reported_without_blocking_checkpoint(self) -> None:
        config_data = json.loads(self.config_path.read_text(encoding="utf-8"))
        config_data["epochs"] = 1
        config_data["accuracy_threshold"] = 0.90
        config_data["output_dir"] = "insufficient-run"
        self.config_path.write_text(json.dumps(config_data), encoding="utf-8")
        result = run_training(load_config(self.config_path))
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.status, "completed")
        alignment = result.report["alignment"]
        self.assertTrue(alignment["alignment_insufficient"])
        self.assertLess(alignment["holdout_accuracy_after"], alignment["accuracy_threshold"])
        self.assertAlmostEqual(
            alignment["accuracy_minus_threshold"],
            alignment["holdout_accuracy_after"] - alignment["accuracy_threshold"],
        )
        self.assertEqual(
            len(alignment["split_statistics"]["holdout"]["policy_reward_margins"]),
            4,
        )
        self.assertTrue(result.checkpoint_path.is_file())


if __name__ == "__main__":
    unittest.main()
