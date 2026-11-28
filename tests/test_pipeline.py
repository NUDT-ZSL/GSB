from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from product_pipeline.config import default_paths
from product_pipeline.db import Repository
from product_pipeline.imaging import read_png
from product_pipeline.config import FrameConfig
from product_pipeline.pipeline import (
    adjust_run,
    compare_runs,
    full_recompute_from,
    resume_run,
    start_full_run,
)
from product_pipeline.reports import quality_report, reuse_report
from product_pipeline.rolling_shutter import estimate_and_correct
from product_pipeline.stabilization import stabilize_frame
from product_pipeline.synthetic import generate_fixtures, load_metadata


class PipelineAcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory(prefix="product-pipeline-test-")
        cls.root = Path(cls.tempdir.name)
        cls.metadata = generate_fixtures(
            cls.root, seed=424242, frame_count=6, width=256, height=180, force=True
        )
        cls.baseline = start_full_run(cls.root)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_deterministic_sample_generation_and_truth(self) -> None:
        other_root = self.root / "determinism"
        first = generate_fixtures(
            other_root, seed=5150, frame_count=5, width=256, height=180, force=True
        )
        first_bytes = {
            frame["distorted_file"]: (
                other_root / "data/fixtures" / frame["distorted_file"]
            ).read_bytes()
            for frame in first["frames"]
        }
        second = generate_fixtures(
            other_root, seed=5150, frame_count=5, width=256, height=180, force=True
        )
        self.assertEqual(first["seed"], second["seed"])
        for frame in second["frames"]:
            path = other_root / "data/fixtures" / frame["distorted_file"]
            self.assertEqual(first_bytes[frame["distorted_file"]], path.read_bytes())
            self.assertIn("pose", frame)
            self.assertIn("rolling_shutter_truth", frame)
        self.assertAlmostEqual(
            first["readout"]["row_readout_seconds"],
            first["frames"][0]["pose"]["row_readout_seconds"],
        )

    def test_full_run_meets_quality_and_persists_parameters(self) -> None:
        summary = self.baseline
        self.assertEqual(summary["status"], "complete")
        self.assertEqual(summary["complete_frames"], 6)
        self.assertTrue(summary["all_deliverable"])
        self.assertEqual(summary["not_deliverable_frames"], [])
        self.assertLess(
            summary["max_line_straightness_px"],
            float(self.metadata["quality_limits"]["line_straightness_px"]),
        )
        self.assertGreater(
            summary["min_label_sharpness_ratio"],
            float(self.metadata["quality_limits"]["label_sharpness_ratio"]),
        )
        self.assertLess(
            abs(summary["median_readout_seconds"] - 0.021) / 0.021, 0.10
        )
        repository = Repository(default_paths(self.root)["database"])
        frames = repository.list_frames(summary["run_id"])
        self.assertEqual(len(frames), 6)
        for frame in frames:
            self.assertEqual(frame["status"], "complete")
            self.assertEqual(len(frame["row_offsets"]), 180)
            self.assertLess(
                frame["truth_validation"]["trajectory_position_error_px"], 0.15
            )
            self.assertLess(
                frame["truth_validation"]["readout_relative_error"], 0.12
            )
            for path in frame["paths"].values():
                self.assertTrue(Path(path).exists(), path)
            self.assertIn("tx", frame["transform"])
            self.assertIn("crop_rect", frame["delivery"])
            self.assertTrue(frame["delivery"]["critical_visible"])

    def test_incremental_recompute_matches_full_recompute(self) -> None:
        baseline_id = self.baseline["run_id"]
        adjusted = adjust_run(
            baseline_id,
            {"smoothing_mode": "strong", "target_width": 240, "target_height": 180},
            2,
            3,
            root=self.root,
        )
        self.assertEqual(adjusted["status"], "complete")
        self.assertEqual(adjusted["reused_frame_count"], 4)
        reuse = reuse_report(adjusted["run_id"], self.root)
        self.assertEqual(
            reuse["reuse_intervals"],
            [
                {
                    "start_frame": 0,
                    "end_frame": 1,
                    "source_run_id": baseline_id,
                    "frames": 2,
                },
                {
                    "start_frame": 4,
                    "end_frame": 5,
                    "source_run_id": baseline_id,
                    "frames": 2,
                },
            ],
        )
        self.assertEqual(reuse["reused_frame_count"], 4)
        quality = quality_report(
            adjusted["run_id"], self.root, start_frame=2, end_frame=3
        )
        self.assertEqual(quality["frames_in_range"], 2)
        self.assertTrue(quality["all_deliverable"])

        full = full_recompute_from(adjusted["run_id"], self.root)
        comparison = compare_runs(
            adjusted["run_id"], full["run_id"], self.root
        )
        self.assertTrue(comparison["all_identical"])
        self.assertEqual(comparison["identical_frames"], 6)

    def test_resume_matches_uninterrupted_run(self) -> None:
        paused = start_full_run(self.root, max_new_frames=2)
        self.assertEqual(paused["status"], "paused")
        self.assertEqual(paused["complete_frames"], 2)
        repository = Repository(default_paths(self.root)["database"])
        self.assertEqual(repository.resume_index(paused["run_id"]), 2)
        resumed = resume_run(paused["run_id"], self.root)
        self.assertEqual(resumed["status"], "complete")
        comparison = compare_runs(
            self.baseline["run_id"], paused["run_id"], self.root
        )
        self.assertTrue(comparison["all_identical"])

    def test_api_validation_is_non_destructive(self) -> None:
        from product_pipeline.api import create_app

        app = create_app(self.root)
        app.config.update(TESTING=True)
        client = app.test_client()
        repository = Repository(default_paths(self.root)["database"])
        before = len(repository.list_runs(1000))

        response = client.post(
            f"/api/runs/{self.baseline['run_id']}/adjust",
            json={"smoothing_mode": "not-a-mode", "start_frame": 1, "end_frame": 2},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"]["code"], "INVALID_PARAMETER")
        self.assertEqual(len(repository.list_runs(1000)), before)

        response = client.post(
            f"/api/runs/{self.baseline['run_id']}/adjust",
            json={"smoothing_mode": "weak", "start_frame": 0, "end_frame": 99},
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.get_json()["error"]["code"], "RANGE_OUT_OF_BOUNDS")
        self.assertEqual(len(repository.list_runs(1000)), before)

        self.assertEqual(client.get("/health").status_code, 200)
        quality = client.get(
            f"/api/runs/{self.baseline['run_id']}/quality?start_frame=0&end_frame=1"
        )
        self.assertEqual(quality.status_code, 200)
        self.assertEqual(quality.get_json()["data"]["frames_in_range"], 2)

    def test_smoothing_window_fallback_is_explicit(self) -> None:
        frame = self.metadata["frames"][4]
        distorted = read_png(
            default_paths(self.root)["fixtures"] / frame["distorted_file"]
        )
        corrected, _ = estimate_and_correct(
            distorted,
            frame["pose"]["vx_px_per_frame"],
            frame["pose"]["vy_px_per_frame"],
            self.metadata["fps"],
        )
        # A deliberate monotonic path makes the requested strong smoothing lag
        # enough to shrink the valid area and trigger the documented fallback.
        history = [{"x": float(index * 2), "y": 0.0} for index in range(20)]
        result = stabilize_frame(
            corrected,
            history[-1],
            history,
            FrameConfig(smoothing_mode="strong", min_crop_ratio=0.985),
            frame,
            self.metadata["scene"],
        )
        transform = result["transform"]
        self.assertTrue(transform["window_fallback"])
        self.assertLess(transform["applied_window"], transform["requested_window"])
        self.assertIn("effective_area_shrink", transform["window_fallback_reason"])
        self.assertGreaterEqual(len(transform["window_attempts"]), 2)


if __name__ == "__main__":
    unittest.main()
