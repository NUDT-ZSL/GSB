from __future__ import annotations

import shutil
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from exhibit_pipeline.audio import classify_sync_offset, load_audio_runtime, process_stage_audio
from exhibit_pipeline.config import load_project
from exhibit_pipeline.geometry import plan_all_geometry, plan_geometry
from exhibit_pipeline.sample_gen import generate_sample_dataset
from exhibit_pipeline.timeline import build_timeline


class PipelineCoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory(prefix="exhibit-pipeline-test-", dir=Path.cwd())
        cls.sample = generate_sample_dataset(cls.temp_dir.name, seed=20261130)
        cls.project = load_project(cls.sample["project"])
        cls.timeline = build_timeline(cls.project)
        cls.audio = load_audio_runtime(cls.project)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def test_integer_timebase_maps_stage_boundaries(self) -> None:
        self.assertEqual(self.timeline.stages[0].start_tick, 0)
        for index, stage in enumerate(self.timeline.stages, start=1):
            self.assertEqual(stage.start_tick, (index - 1) * 180000)
            self.assertEqual(stage.end_tick, index * 180000)
            self.assertEqual(stage.start_frame, (index - 1) * 60)
            self.assertEqual(stage.end_frame, index * 60)
            self.assertEqual(stage.start_sample, (index - 1) * 96000)
            self.assertEqual(stage.end_sample, index * 96000)
            self.assertEqual(
                float(Fraction(stage.start_tick, self.project.timebase.tick_hz)),
                float(stage.stage["start_s"]),
            )

    def test_frame_conversion_marks_interpolated_frames(self) -> None:
        first = self.timeline.stages[0]
        self.assertEqual(first.interpolated_frames, 48)
        self.assertEqual(first.real_frames_used, 12)
        self.assertTrue(any(row["is_interpolated"] for row in first.frame_rows))
        self.assertTrue(all(not row["counts_as_real_for_bitrate"] for row in first.frame_rows if row["is_interpolated"]))
        self.assertEqual(self.timeline.stages[2].interpolated_frames, 0)

    def test_field_order_and_scan_jitter_detection(self) -> None:
        clean = self.timeline.stages[3].field_analysis
        mislabel = self.timeline.stages[4].field_analysis
        jitter = self.timeline.stages[5].field_analysis
        self.assertIsNotNone(clean)
        self.assertIsNotNone(mislabel)
        self.assertIsNotNone(jitter)
        self.assertEqual(clean.detected_order, "top_first")
        self.assertFalse(clean.scan_jitter_detected)
        self.assertEqual(mislabel.detected_order, "bottom_first")
        self.assertFalse(mislabel.field_order_matches)
        self.assertTrue(jitter.scan_jitter_detected)
        self.assertGreater(jitter.jitter_px, jitter.jitter_threshold_px)

    def test_geometry_preserves_dar_and_contains_content(self) -> None:
        plans = plan_all_geometry(self.timeline.stages, self.project.raw["terminals"])
        for plan in plans.values():
            self.assertLessEqual(plan.dar_error, 0.005)
            self.assertTrue(plan.within_canvas)
            self.assertGreaterEqual(plan.content_x, 0)
            self.assertGreaterEqual(plan.content_y, 0)
            self.assertLessEqual(plan.content_x + plan.content_width, plan.target_width)
            self.assertLessEqual(plan.content_y + plan.content_height, plan.target_height)

    def test_audio_sync_classification_and_stage_loudness(self) -> None:
        stage = self.timeline.stages[1]
        result = process_stage_audio(self.audio, self.timeline, stage, "projection", self.project.terminal("projection"))
        self.assertEqual(result.offset_classification, "audio_resample_direction")
        self.assertAlmostEqual(result.narration_loudness_lufs, -20.0, delta=0.2)
        self.assertAlmostEqual(result.ambience_loudness_lufs, -31.0, delta=0.2)
        self.assertEqual(classify_sync_offset(33.333, 20.0, 30.0), "frame_timebase")
        self.assertEqual(classify_sync_offset(27.3, 20.0, 30.0), "audio_resample_direction")


if __name__ == "__main__":
    unittest.main()

