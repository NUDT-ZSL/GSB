"""Core acceptance tests for matching, validation, truth, and reruns."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from insect_audit.config import AnalysisConfig
from insect_audit.db import persist_analysis, query_photo
from insect_audit.matching import optimal_class_constrained_assignment
from insect_audit.models import Box
from insect_audit.pipeline import build_report, snapshot_from_report
from insect_audit.synthetic import generate_synthetic_dataset


def _box(box_id: str, annotator: str, label: str, coordinates: tuple[float, ...]) -> Box:
    return Box(
        box_id=box_id,
        photo_id="P1",
        annotator_id=annotator,
        label=label,
        x1=coordinates[0],
        y1=coordinates[1],
        x2=coordinates[2],
        y2=coordinates[3],
    )


class MatchingTests(unittest.TestCase):
    def test_class_constraint_rejects_overlapping_cross_class_boxes(self) -> None:
        baseline = [_box("b1", "a", "Diptera", (0, 0, 10, 10))]
        peer = [_box("p1", "b", "Hemiptera", (0, 0, 10, 10))]
        matched, base_unmatched, peer_unmatched = optimal_class_constrained_assignment(
            baseline, peer, min_iou=0.5
        )
        self.assertEqual(matched, [])
        self.assertEqual(base_unmatched, [0])
        self.assertEqual(peer_unmatched, [0])

    def test_one_to_one_matching_is_optimal(self) -> None:
        baseline = [
            _box("b1", "a", "Diptera", (0, 0, 10, 10)),
            _box("b2", "a", "Diptera", (20, 0, 30, 10)),
        ]
        peer = [
            _box("p1", "b", "Diptera", (1, 1, 11, 11)),
            _box("p2", "b", "Diptera", (19, 1, 29, 11)),
        ]
        matched, base_unmatched, peer_unmatched = optimal_class_constrained_assignment(
            baseline, peer, min_iou=0.1
        )
        matched_ids = {(baseline[i].box_id, peer[j].box_id) for i, j, _iou in matched}
        self.assertEqual(matched_ids, {("b1", "p1"), ("b2", "p2")})
        self.assertEqual(base_unmatched, [])
        self.assertEqual(peer_unmatched, [])


class SyntheticAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tempdir.name)
        cls.dataset_dir = cls.root / "dataset"
        cls.db_path = cls.root / "audit.db"
        cls.truth = generate_synthetic_dataset(
            cls.dataset_dir,
            seed=314159,
            photo_count=20,
            inject_invalid=True,
        )
        cls.config = AnalysisConfig(seed=314159)
        cls.report = build_report(
            cls.dataset_dir,
            cls.config,
            cls.dataset_dir / "truth.json",
        )
        cls.snapshot = snapshot_from_report(cls.report)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_ground_truth_checks_pass(self) -> None:
        verification = self.report["truth_verification"]
        self.assertTrue(verification["passed"])
        self.assertEqual(verification["check_count"], verification["passed_check_count"])

    def test_fixed_seed_generation_is_reproducible(self) -> None:
        repeat_dir = self.root / "dataset_repeat"
        repeat_truth = generate_synthetic_dataset(
            repeat_dir,
            seed=314159,
            photo_count=20,
            inject_invalid=True,
        )
        self.assertEqual(repeat_truth, self.truth)
        self.assertEqual(
            (repeat_dir / "annotations.json").read_bytes(),
            (self.dataset_dir / "annotations.json").read_bytes(),
        )

    def test_parse_rejections_are_individual(self) -> None:
        codes = {(row["box_id"], row["code"]) for row in self.report["parse_anomalies"]}
        expected = {
            (row["box_id"], row["code"])
            for row in self.truth["injected"]["expected_rejections"]
        }
        self.assertEqual(codes, expected)
        self.assertEqual(self.report["parse_summary"]["rejected_record_count"], len(expected))

    def test_systematic_and_typo_attributions(self) -> None:
        clusters = self.report["clusters"]
        systematic_photos = {
            photo_id
            for cluster in clusters
            if cluster["attribution"] == "systematic_caliber_disagreement"
            for photo_id in cluster["photo_ids"]
        }
        expected_photos = {
            photo_id
            for injection in self.truth["injected"]["systematic_caliber_disagreements"]
            for photo_id in injection["photo_ids"]
        }
        self.assertEqual(systematic_photos, expected_photos)
        for injection in self.truth["injected"]["isolated_typos"]:
            owner = [
                cluster
                for cluster in clusters
                for member in cluster["members"]
                if member["box_id"] == injection["box_id"]
            ]
            self.assertEqual(len(owner), 1)
            self.assertEqual(owner[0]["attribution"], "random_typo")
            self.assertEqual(owner[0]["member_count"], 1)

    def test_single_annotator_branch(self) -> None:
        single = self.truth["expected"]["single_annotator_branch_photo_ids"]
        rows = {row["photo_id"]: row for row in self.report["photo_baselines"]}
        rankings = {row["photo_id"]: row for row in self.report["photo_rankings"]}
        for photo_id in single:
            self.assertTrue(rows[photo_id]["single_annotator_branch"])
            self.assertEqual(rows[photo_id]["peer_annotator_count"], 0)
            self.assertEqual(rankings[photo_id]["suggested_action"], "supplemental_labeling")
            self.assertIn(
                "single_annotator",
                {item["source"] for item in rankings[photo_id]["trigger_sources"]},
            )

    def test_rerun_and_photo_query(self) -> None:
        first = persist_analysis(self.db_path, self.snapshot)
        second = persist_analysis(self.db_path, self.snapshot)
        self.assertEqual(first["status"], "stored")
        self.assertEqual(second["status"], "compared")
        self.assertTrue(second["identical"])
        self.assertEqual(second["difference_count"], 0)
        photo = query_photo(
            self.db_path,
            self.report["batch_id"],
            self.truth["injected"]["isolated_typos"][0]["photo_id"],
        )
        self.assertTrue(photo["found"])
        self.assertIsNotNone(photo["ranking"])
        self.assertGreaterEqual(len(photo["matches"]), 1)

    def test_union_denominator_mode(self) -> None:
        union_report = build_report(
            self.dataset_dir,
            AnalysisConfig(seed=314159, denominator_mode="union"),
            self.dataset_dir / "truth.json",
        )
        self.assertTrue(union_report["truth_verification"]["passed"])
        self.assertEqual(union_report["batch_metric"]["denominator_mode"], "union")

    def test_insufficient_annotator_is_marked(self) -> None:
        outputs = {
            row["annotator_id"]: row for row in self.report["annotator_summary"]
        }
        self.assertGreaterEqual(
            sum(1 for row in outputs.values() if row["insufficient_data"]), 1
        )
        gamma = outputs["vol_gamma"]
        self.assertTrue(gamma["needs_training"])
        self.assertIn("培训", gamma["training_hint"])


if __name__ == "__main__":
    unittest.main()
