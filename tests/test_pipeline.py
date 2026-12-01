from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from weld_curriculum.checkpoint import (
    BUCKET_SNAPSHOT_VERSION,
    load_checkpoint,
)
from weld_curriculum.config import (
    CLASS_NAMES,
    DEFAULT_CONFIG,
    FEATURE_NAMES,
    RoundConfig,
)
from weld_curriculum.difficulty import (
    assign_buckets,
    calculate_difficulty_scores,
    derive_bucket_boundaries,
    validate_difficulty_against_truth,
)
from weld_curriculum.errors import BusinessError
from weld_curriculum.generator import generate_samples
from weld_curriculum.pipeline import run_pipeline
from weld_curriculum.records import (
    SampleRecord,
    validate_sample_rows,
)
from weld_curriculum.reporting import build_hard_review_list
from weld_curriculum.sampling import CurriculumSampler


def _generated_rows() -> list[dict[str, object]]:
    return [
        {
            "sample_id": sample.sample_id,
            "label": sample.label,
            "initial_loss": sample.initial_loss,
            "confidence": sample.confidence,
            "analytic_difficulty": sample.analytic_difficulty,
            **dict(zip(FEATURE_NAMES, sample.features, strict=True)),
        }
        for sample in generate_samples()
    ]


class DifficultyAndSamplingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        validated = validate_sample_rows(_generated_rows())
        cls.samples: list[SampleRecord] = validated.valid_samples
        scored = calculate_difficulty_scores(
            cls.samples, DEFAULT_CONFIG.difficulty
        )
        cls.boundaries = derive_bucket_boundaries(
            scored, DEFAULT_CONFIG.difficulty
        )
        cls.samples = assign_buckets(scored, cls.boundaries)

    def test_generator_is_deterministic(self) -> None:
        first = generate_samples(seed=20261201, sample_count=240)
        second = generate_samples(seed=20261201, sample_count=240)
        self.assertEqual(first, second)

    def test_analytic_truth_controls_rank_boundaries_and_hard_subset(self) -> None:
        report = validate_difficulty_against_truth(self.samples)
        self.assertTrue(report.score_order_matches_truth)
        self.assertTrue(report.assigned_bucket_matches_truth)
        self.assertTrue(report.hard_subset_matches)
        self.assertLess(report.max_absolute_error, 1e-12)
        self.assertEqual(
            self.boundaries.truth_counts,
            {"easy": 96, "medium": 96, "hard": 48},
        )
        self.assertEqual(len(report.assigned_hard_ids), 48)

    def test_curriculum_early_rounds_and_quotas(self) -> None:
        config = RoundConfig()
        sampler = CurriculumSampler(self.samples, config, seed=config.seed)
        for round_no in range(1, config.total_rounds + 1):
            plan = sampler.plan_round(round_no)
            self.assertEqual(len(plan.draws), config.samples_per_round)
            self.assertEqual(
                plan.class_distribution,
                {
                    class_name: config.class_quota_per_step[class_name]
                    * config.steps_per_round
                    for class_name in CLASS_NAMES
                },
            )
            if round_no < config.hard_recycle_start_round:
                self.assertEqual(plan.bucket_weights["hard"], 0.0)
                self.assertEqual(plan.bucket_distribution["hard"], 0)
            else:
                self.assertGreater(plan.bucket_weights["hard"], 0.0)
        self.assertGreater(plan.bucket_distribution["hard"], 0)

    def test_round_config_and_weight_errors_have_field_codes(self) -> None:
        invalid_start = replace(RoundConfig(), hard_recycle_start_round=0)
        with self.assertRaises(BusinessError) as caught:
            invalid_start.validate()
        self.assertEqual(caught.exception.code, "E_ROUND_CONFIG_RANGE")
        self.assertEqual(caught.exception.field, "hard_recycle_start_round")

        invalid_weight = replace(RoundConfig(), easy_weight_start=-0.1)
        with self.assertRaises(BusinessError) as caught:
            invalid_weight.validate()
        self.assertEqual(caught.exception.code, "E_BUCKET_WEIGHT_NEGATIVE")
        self.assertEqual(caught.exception.field, "easy_weight_start")

    def test_invalid_sample_is_rejected_but_valid_batch_survives(self) -> None:
        rows = _generated_rows()[:3]
        missing = dict(rows[1])
        missing.pop("rust_area")
        bad_confidence = dict(rows[2])
        bad_confidence["confidence"] = 1.25
        report = validate_sample_rows([rows[0], missing, bad_confidence])
        self.assertEqual(len(report.valid_samples), 1)
        self.assertEqual(report.issues[0].code, "E_SAMPLE_FEATURE_DIM")
        self.assertEqual(report.issues[0].field, "rust_area")
        self.assertEqual(report.issues[1].code, "E_SAMPLE_CONFIDENCE_RANGE")
        self.assertEqual(report.issues[1].field, "confidence")

    def test_numeric_csv_strings_are_parsed_as_numbers(self) -> None:
        row = _generated_rows()[0]
        csv_row = {key: str(value) for key, value in row.items()}
        sample = validate_sample_rows([csv_row]).valid_samples[0]
        self.assertEqual(sample.sample_id, row["sample_id"])
        self.assertEqual(sample.label, row["label"])
        self.assertAlmostEqual(sample.features[0], float(row["rust_area"]))


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.output_dir = Path(cls.tempdir.name)
        cls.summary = run_pipeline(cls.output_dir)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_pipeline_and_reference_pass(self) -> None:
        self.assertEqual(self.summary["status"], "PASS")
        reference = json.loads(
            (self.output_dir / "reference_check.json").read_text(encoding="utf-8")
        )
        self.assertEqual(reference["status"], "PASS")
        self.assertEqual(self.summary["hard_review"]["inconsistent_count"], 0)

    def test_resume_sequence_is_exact(self) -> None:
        audit = json.loads(
            (self.output_dir / "resume_audit.json").read_text(encoding="utf-8")
        )
        self.assertEqual(audit["status"], "PASS")
        self.assertIsNone(audit["first_mismatch_round"])
        self.assertEqual(audit["rounds_compared"], 8)

    def test_checkpoint_strategy_and_snapshot_mismatch_codes(self) -> None:
        probe = self.output_dir / "checkpoints" / "curriculum_resume_probe.npz"
        with self.assertRaises(BusinessError) as caught:
            load_checkpoint(
                probe,
                expected_strategy_name="control",
                expected_strategy_id="fixed_order_v1",
            )
        self.assertEqual(caught.exception.code, "E_CHECKPOINT_STRATEGY_MISMATCH")
        self.assertEqual(caught.exception.field, "strategy_name")

        with self.assertRaises(BusinessError) as caught:
            load_checkpoint(
                probe,
                expected_strategy_name="curriculum",
                expected_strategy_id="curriculum_bucket_v1",
                expected_snapshot_version=BUCKET_SNAPSHOT_VERSION,
                expected_snapshot_hash="deliberately-wrong-hash",
            )
        self.assertEqual(
            caught.exception.code,
            "E_CHECKPOINT_BUCKET_SNAPSHOT_MISMATCH",
        )
        self.assertEqual(
            caught.exception.field, "bucket_snapshot_hash"
        )

    def test_corrupt_hard_sample_trace_is_reported_not_dropped(self) -> None:
        db_path = self.output_dir / "weld_training.sqlite3"
        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        try:
            hard_id = connection.execute(
                "SELECT sample_id FROM samples WHERE bucket='hard' ORDER BY sample_id LIMIT 1"
            ).fetchone()["sample_id"]
            connection.execute(
                "DELETE FROM sampling_events WHERE strategy='curriculum' AND sample_id=?",
                (hard_id,),
            )
            connection.commit()
            samples = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM samples ORDER BY sample_id"
                ).fetchall()
            ]
            items, summary = build_hard_review_list(
                connection, samples, RoundConfig()
            )
            self.assertEqual(summary["inconsistent_count"], 1)
            self.assertIn(
                hard_id,
                [item["sample_id"] for item in items if item["consistency_status"] == "inconsistent"],
            )
            self.assertEqual(len(items), 48)
        finally:
            connection.rollback()
            connection.close()

    def test_partially_invalid_csv_still_trains_and_resumes(self) -> None:
        rows = _generated_rows()
        rows[0]["confidence"] = 1.5
        with tempfile.TemporaryDirectory() as temporary:
            output_dir = Path(temporary)
            summary = run_pipeline(output_dir, sample_rows=rows)
            self.assertEqual(summary["status"], "PASS")
            self.assertEqual(summary["rejected_sample_count"], 1)
            self.assertEqual(summary["sample_count"], 239)
            connection = sqlite3.connect(output_dir / "weld_training.sqlite3")
            try:
                metadata_count = connection.execute(
                    """
                    SELECT sample_count FROM checkpoint_metadata
                    WHERE strategy_name='curriculum' AND round_no=12
                    """
                ).fetchone()[0]
            finally:
                connection.close()
            self.assertEqual(metadata_count, 239)
            audit = json.loads(
                (output_dir / "resume_audit.json").read_text(encoding="utf-8")
            )
            self.assertEqual(audit["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
