"""Regression tests for the auditory masking laboratory."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from auditory_lab.analysis import run_candidate, write_candidate_artifacts
from auditory_lab.data import DEFAULT_EXPERIMENT, generate_sample, save_sample
from auditory_lab.json_utils import read_json
from auditory_lab.masking import MaskingModelConfig
from auditory_lab.snapshots import verify_snapshot
from auditory_lab.transforms import (
    forward_transform,
    inverse_transform,
    transform_names,
)


class TransformTests(unittest.TestCase):
    def test_integer_transforms_are_repeatable_and_exactly_reversible(self) -> None:
        rng = np.random.default_rng(20261204)
        for length in (128, 256, 512):
            frame = rng.integers(-32768, 32768, length, dtype=np.int64)
            for transform in transform_names():
                first_real, first_imag = forward_transform(frame, transform)
                second_real, second_imag = forward_transform(frame, transform)
                self.assertTrue(np.array_equal(first_real, second_real))
                self.assertTrue(np.array_equal(first_imag, second_imag))
                reconstructed = inverse_transform(
                    first_real, first_imag, transform
                )
                self.assertTrue(np.array_equal(reconstructed, frame))


class AnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp_dir.name)
        cls.experiment = copy.deepcopy(DEFAULT_EXPERIMENT)
        sample_path = cls.root / "lab_mix_v1.npz"
        cls.experiment["sample_file"] = str(sample_path)
        cls.samples = generate_sample(cls.experiment)
        cls.sample_metadata = save_sample(sample_path, cls.experiment)
        cls.candidate = cls.experiment["candidates"][0]
        cls.model = MaskingModelConfig.from_dict(cls.experiment["model"])
        cls.result = run_candidate(
            cls.experiment,
            cls.candidate,
            cls.samples,
            cls.sample_metadata,
            cls.model,
        )
        cls.config_dir = cls.root / "config" / cls.candidate["id"]
        cls.snapshot = write_candidate_artifacts(cls.result, cls.config_dir)
        cls.result["snapshot_version_hash"] = cls.snapshot["version_hash"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def test_transform_roundtrip_is_recorded(self) -> None:
        self.assertTrue(self.result["roundtrip"]["exact"])
        self.assertTrue(self.result["roundtrip"]["repeatable"])
        self.assertEqual(self.result["roundtrip"]["max_abs_error"], 0)

    def test_reference_thresholds_and_marks_match(self) -> None:
        comparison = self.result["reference_comparison"]
        self.assertTrue(comparison["passed"])
        self.assertLessEqual(
            comparison["max_abs_error_db"], self.model.reference_tolerance_db
        )
        self.assertEqual(comparison["frames_exceeding_tolerance_count"], 0)
        self.assertEqual(comparison["threshold_mismatch_band_count"], 0)

    def test_hard_bit_budget_is_respected(self) -> None:
        allocation = self.result["allocation"]
        self.assertTrue(
            np.all(allocation.frame_bits_total <= allocation.frame_bit_budget)
        )
        self.assertTrue(self.result["bitrate"]["hard_constraint_respected"])
        self.assertLessEqual(
            self.result["bitrate"]["allocated_total_bits"],
            self.result["bitrate"]["allowed_total_bits"],
        )

    def test_known_tone_noise_and_temporal_checks_pass(self) -> None:
        checks = self.result["checks"]
        self.assertTrue(all(check["passed"] for check in checks))
        pure_tone_checks = [
            check for check in checks if check["kind"] == "pure_tone_local_max"
        ]
        self.assertGreaterEqual(len(pure_tone_checks), 2)
        temporal_checks = [
            check for check in checks if check["kind"] == "temporal_decay"
        ]
        self.assertEqual(len(temporal_checks), 1)
        sequence = temporal_checks[0]["temporal_mask_db_spl_sequence"]
        self.assertTrue(all(
            sequence[index + 1] <= sequence[index]
            for index in range(len(sequence) - 1)
        ))

    def test_audible_distortion_is_localisable(self) -> None:
        distortion = self.result["distortion"]
        self.assertGreaterEqual(distortion["audible_band_count"], 1)
        self.assertGreater(distortion["audible_distortion_ratio"], 0.0)
        self.assertGreater(distortion["worst_excess_db"], 0.0)
        self.assertTrue(
            (self.config_dir / "over_threshold.csv").exists()
            or (self.config_dir / "distortion_bands.csv").exists()
        )

    def test_snapshot_rerun_matches_item_by_item(self) -> None:
        verification = verify_snapshot(
            self.config_dir / "snapshot.json",
            Path(self.sample_metadata["path"]),
            self.root,
        )
        self.assertTrue(verification["passed"])
        self.assertEqual(verification["status"], "verified_same_version")
        self.assertTrue(verification["thresholds_match"])
        self.assertTrue(verification["allocation_match"])

    def test_changed_model_parameter_is_rejected(self) -> None:
        changed = read_json(self.config_dir / "snapshot.json")
        changed["model"]["post_masking_decay_db_per_frame"] += 1.0
        changed_path = self.root / "changed_snapshot.json"
        changed_path.write_text(json.dumps(changed), encoding="utf-8")
        verification = verify_snapshot(
            changed_path, Path(self.sample_metadata["path"]), self.root
        )
        self.assertFalse(verification["passed"])
        self.assertEqual(verification["status"], "rejected")
        self.assertEqual(verification["reason"], "version_mismatch")

    def test_changed_current_experiment_is_rejected(self) -> None:
        changed_experiment = copy.deepcopy(self.experiment)
        changed_experiment["model"]["post_masking_decay_db_per_frame"] += 1.0
        verification = verify_snapshot(
            self.config_dir / "snapshot.json",
            Path(self.sample_metadata["path"]),
            self.root,
            current_experiment=changed_experiment,
        )
        self.assertFalse(verification["passed"])
        self.assertEqual(verification["status"], "rejected")
        self.assertEqual(
            verification["reason"], "current_experiment_version_mismatch"
        )


if __name__ == "__main__":
    unittest.main()

