from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from driver_analyzer.config import AnalysisConfig
from driver_analyzer.features import extract_features, metric_rows
from driver_analyzer.generator import generate_dataset
from driver_analyzer.incremental import incremental_reanalysis
from driver_analyzer.pipeline import run_analysis
from driver_analyzer.reporting import event_frame_labels


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dataset = generate_dataset(seed=42)
        cls.config = AnalysisConfig()
        cls.features = extract_features(cls.dataset.frames, cls.config)
        cls.result = run_analysis(
            cls.dataset.frames,
            cls.dataset.timestamps,
            cls.config,
            truth=cls.dataset.truth,
            features=cls.features,
        )

    def test_metric_components_are_recomputable(self) -> None:
        histograms = self.features.histograms
        expected = np.mean(
            1.0
            - np.sum(
                np.sqrt(
                    histograms[59].reshape(3, -1)
                    * histograms[60].reshape(3, -1)
                ),
                axis=1,
            )
        )
        self.assertAlmostEqual(self.features.hist_distance[60], expected, places=12)
        rows = metric_rows(self.result.metrics)
        for frame in (60, 126, 214, 292, 320):
            row = rows[frame]
            self.assertAlmostEqual(
                row["formula_check"], row["combined_metric"], places=12
            )
            self.assertGreaterEqual(row["hist_distance"], 0.0)
            self.assertLessEqual(row["hist_distance"], 1.0)
        channel_sums = histograms[60].reshape(3, -1).sum(axis=1)
        np.testing.assert_allclose(channel_sums, np.ones(3), atol=1e-12)

    def test_boundaries_match_truth_and_false_cuts_are_removed(self) -> None:
        self.assertEqual(
            self.result.boundaries,
            self.dataset.truth["true_boundaries"],
        )
        reason_by_frame = {
            item["frame"]: item["reason"]
            for item in self.result.boundary_analysis.rejected_candidates
        }
        self.assertIn("timestamp_gap", reason_by_frame[100])
        self.assertIn("direction_flip", reason_by_frame[320])
        self.assertTrue(
            self.result.boundary_analysis.suppressed_candidates,
            "the sample must exercise minimum-shot suppression",
        )
        self.assertIsNotNone(self.result.validation)
        self.assertTrue(self.result.validation["passed"])

    def test_short_segment_merge_is_guarded(self) -> None:
        merge = self.result.boundary_analysis.merge_report
        self.assertEqual(merge["boundary_count_before"], 5)
        self.assertEqual(merge["boundary_count_after"], 4)
        self.assertEqual(len(merge["merges"]), 1)
        removed = {
            item["removed_boundary_frame"] for item in merge["merges"]
        }
        self.assertFalse(
            removed.intersection(self.dataset.truth["true_boundaries"])
        )
        self.assertEqual(merge["merges"][0]["measurement_interval_start"], 352)
        self.assertGreaterEqual(
            merge["merges"][0]["similarity"]["combined_similarity"], 0.0
        )

    def test_operation_events_and_association(self) -> None:
        labels = {event.label for event in self.result.events}
        self.assertEqual(labels, {"start", "turn", "lane_change", "stop"})
        associations = {
            item["event"]["label"]: item
            for item in self.result.associations["associations"]
        }
        self.assertTrue(associations["lane_change"]["contains_shot_change"])
        self.assertIn(214, associations["lane_change"]["crossed_boundary_frames"])
        for association in associations.values():
            self.assertTrue(association["suggested_edit_points"])
            for point in association["suggested_edit_points"]:
                for key in (
                    "metric",
                    "threshold",
                    "confidence",
                    "hist_distance",
                    "edge_change",
                    "motion_residual",
                    "trace",
                ):
                    self.assertIn(key, point)
        match_by_label = {
            match["truth"]["label"]: match
            for match in self.result.validation["events"]
            if match["truth"] is not None and match["detected"] is not None
        }
        for label in ("start", "turn", "lane_change", "stop"):
            self.assertGreaterEqual(match_by_label[label]["interval_iou"], 0.90)

    def test_incremental_matches_full_recomputation(self) -> None:
        updated = AnalysisConfig(
            hist_weight=0.52,
            edge_weight=0.31,
            motion_weight=0.17,
            threshold_multiplier=3.2,
            min_shot_length=16,
        )
        incremental, consistency = incremental_reanalysis(
            self.result,
            updated,
            self.dataset.frames,
            self.dataset.timestamps,
            truth=self.dataset.truth,
        )
        full = run_analysis(
            self.dataset.frames,
            self.dataset.timestamps,
            updated,
            truth=self.dataset.truth,
            features=self.features,
        )
        self.assertTrue(consistency.passed)
        self.assertIsNone(consistency.first_divergence_frame)
        self.assertEqual(incremental.boundaries, full.boundaries)
        self.assertEqual(
            event_frame_labels(incremental.events, self.features.frame_count),
            event_frame_labels(full.events, self.features.frame_count),
        )
        np.testing.assert_array_equal(
            incremental.metrics.combined, full.metrics.combined
        )

    def test_cli_writes_traceable_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            completed = subprocess.run(
                [
                    sys.executable,
                    "run_analysis.py",
                    "--output-dir",
                    directory,
                    "--quiet",
                ],
                cwd=Path(__file__).resolve().parents[1],
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            output = Path(directory)
            for name in (
                "metrics.csv",
                "histograms.csv",
                "metric_schema.json",
                "boundaries.json",
                "events.json",
                "associations.json",
                "affected_intervals.json",
                "consistency.json",
                "incremental/full_recheck_equivalence.json",
            ):
                self.assertTrue((output / name).exists(), name)
            consistency = json.loads(
                (output / "consistency.json").read_text(encoding="utf-8")
            )
            self.assertTrue(consistency["full_recheck_equivalence"]["passed"])


if __name__ == "__main__":
    unittest.main()
