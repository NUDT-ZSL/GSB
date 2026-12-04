"""Acceptance tests using only the Python standard library."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from orienteering.analysis import analyze
from orienteering.generator import build_default_dataset
from orienteering.incremental import (
    RevisionSpec,
    TerrainChange,
    revise_and_compare,
)
from orienteering.model import load_dataset, save_dataset


ROOT = Path(__file__).resolve().parent.parent


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dataset = build_default_dataset()
        cls.snapshot = analyze(cls.dataset)

    def test_dataset_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "terrain.json"
            save_dataset(self.dataset, path)
            loaded = load_dataset(path)
        self.assertEqual(loaded.seed, 42)
        self.assertEqual(loaded.terrain.width, 21)
        self.assertEqual(loaded.terrain.height, 17)
        self.assertEqual(loaded.course_order, [1, 2, 3, 4, 5, 6])
        self.assertEqual(len(loaded.truths), 3)

    def test_visibility_truth_per_checkpoint(self) -> None:
        result = self.snapshot.visibility_truth_verification
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["results"]), 6)
        for item in result["results"]:
            self.assertTrue(item["ok"], item)
            self.assertTrue(item["checks"]["visible_count"])
            self.assertTrue(item["checks"]["fingerprint"])
            self.assertTrue(item["checks"]["must_see"])
            self.assertTrue(item["checks"]["must_not_see"])

    def test_three_attribution_branches(self) -> None:
        result = self.snapshot.truth_verification
        self.assertTrue(result["ok"])
        cases = {item["case"]: item for item in result["cases"]}
        self.assertEqual(cases["ridge_occlusion"]["detail"]["selected_branch"], "ridge")
        self.assertEqual(cases["ridge_occlusion"]["detail"]["occluder"], [8, 8])
        self.assertEqual(
            cases["out_of_bounds"]["detail"]["selected_branch"], "out_of_bounds"
        )
        self.assertEqual(
            cases["order_exclusive"]["detail"]["selected_branch"], "order_exclusive"
        )
        self.assertEqual(cases["order_exclusive"]["detail"]["pair"], [5, 6])

    def test_dual_channel_disagreement_is_explained(self) -> None:
        total = sum(
            self.snapshot.comparisons[cid]["difference_count"]
            for cid in self.dataset.course_order
        )
        self.assertGreater(total, 0)
        for cid in self.dataset.course_order:
            comparison = self.snapshot.comparisons[cid]
            self.assertEqual(comparison["strict_method"], "ray")
            for item in comparison["differences"]:
                self.assertIn("cause", item)
                self.assertIn("strict_source", item)

    def test_incremental_and_full_are_equal(self) -> None:
        revisions = [
            RevisionSpec(checkpoint_id=2, x=14, y=5),
            RevisionSpec(
                terrain_changes=[
                    TerrainChange(8, 8, elevation=5, passable=True)
                ]
            ),
            RevisionSpec(checkpoint_id=4, x=22, y=4),
        ]
        for revision in revisions:
            with self.subTest(revision=revision.to_dict()):
                result = revise_and_compare(self.dataset, revision)
                self.assertTrue(
                    result["dependency_closure"]["visibility_recompute"]
                )
                self.assertTrue(result["comparison"]["equal"])
                self.assertEqual(result["comparison"]["difference_set"], [])

    def test_cli_verify(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(ROOT / "main.py"), "verify", "--json"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        data = json.loads(completed.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(
            data["attribution_truth"]["cases"][0]["case"],
            "ridge_occlusion",
        )


if __name__ == "__main__":
    unittest.main()
