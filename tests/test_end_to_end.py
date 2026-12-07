"""End-to-end deterministic generator, analyzer, verifier and SQLite tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from proofing_analyzer.config import GeneratorConfig
from proofing_analyzer.generator import generate_dataset
from proofing_analyzer.pipeline import analyze_dataset
from proofing_analyzer.storage import AnalysisStore, query_frame
from proofing_analyzer.validation import verify_analysis


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory(prefix="proofing-test-")
        cls.root = Path(cls.temporary.name)
        cls.generator_config = GeneratorConfig(
            seed=123456,
            frame_count=80,
            interval_s=20.0,
            width=320,
            height=240,
            not_proofed_end=12,
            proofing_end=45,
            complete_end=60,
        )
        cls.data_dir = cls.root / "data"
        cls.generation = generate_dataset(cls.data_dir, cls.generator_config)
        cls.analysis_dir = cls.root / "analysis"
        cls.db_path = cls.root / "proofing.sqlite3"
        cls.analysis = analyze_dataset(
            cls.data_dir / "manifest.json",
            cls.analysis_dir,
            db_path=cls.db_path,
            save_masks=True,
        )
        cls.batch = cls.analysis["batches"][0]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_generator_and_ground_truth_are_deterministic(self) -> None:
        repeat_dir = self.root / "data_repeat"
        repeat = generate_dataset(repeat_dir, self.generator_config)
        self.assertEqual(self.generation["artifact_sha256"], repeat["artifact_sha256"])
        truth = self.data_dir / "truth.json"
        repeated_truth = repeat_dir / "truth.json"
        self.assertEqual(
            Path(truth).read_text(encoding="utf-8").replace(str(self.data_dir), ""),
            Path(repeated_truth)
            .read_text(encoding="utf-8")
            .replace(str(repeat_dir), ""),
        )
        self.assertEqual(self.generation["transitions"], repeat["transitions"])

    def test_stage_transitions_and_mask_overlap(self) -> None:
        verification = verify_analysis(
            self.analysis_dir / "analysis.json", self.data_dir / "truth.json"
        )
        self.assertTrue(verification["passed"], verification["overall"])
        self.assertGreaterEqual(verification["overall"]["stage_accuracy"], 0.95)
        self.assertEqual(verification["overall"]["transition_match_rate"], 1.0)
        expected_frames = [12, 45, 60]
        predicted_frames = [item["frame_index"] for item in self.batch["transitions"]]
        self.assertEqual(predicted_frames, expected_frames)
        self.assertGreaterEqual(verification["overall"]["mask_iou_mean"], 0.75)

    def test_review_and_overproof_evidence_are_present(self) -> None:
        self.assertTrue(self.batch["reviews"])
        overproof_transition = next(
            item for item in self.batch["transitions"] if item["to_stage"] == "overproof"
        )
        self.assertEqual(overproof_transition["condition"], "overproof")
        self.assertIn("area_ratio", overproof_transition["evidence"])
        self.assertIn("bbox_expansion_rate", overproof_transition["evidence"])
        self.assertIn("texture_roughness", overproof_transition["evidence"])
        self.assertTrue(
            any(item["insufficient_evidence"] for item in self.batch["transitions"])
        )

    def test_sqlite_playback_and_environment_version_mismatch(self) -> None:
        last_frame = self.generator_config.frame_count - 1
        result = query_frame(self.db_path, "B001", last_frame)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["stage"], "overproof")
        self.assertIn("why", result["decision_explanation"])
        self.assertGreater(len(result["decision_explanation"]["factors"]), 0)
        self.assertFalse(result["environment_version_mismatch"])

        mismatched = query_frame(
            self.db_path,
            "B001",
            last_frame,
            current_environment_version="env-2027-v2",
        )
        assert mismatched is not None
        self.assertTrue(mismatched["environment_version_mismatch"])
        with AnalysisStore(self.db_path) as store:
            batches = store.batches("env-2027-v2")
        self.assertTrue(batches[0]["environment_version_mismatch"])


if __name__ == "__main__":
    unittest.main()
