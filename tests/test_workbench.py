from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from workbench.config import clone_config, dependency_closure
from workbench.keying import estimate_sequence, keying_quality
from workbench.render import render_sequence, window_geometry
from workbench.rerender import compare_sequences, local_rerender
from workbench.synth import build_revision_configs, build_sample_config, generate_sample
from workbench.validation import keyword_window_conflicts, validate_config


class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tmp_path = Path(cls.tmp.name)
        cls.config = build_sample_config()
        cls.sample = generate_sample(cls.config, cls.tmp_path / "sample")
        cls.timestamps = cls.sample["timestamps"]
        cls.main_frames = cls.sample["main_frames"]
        cls.alpha, cls.foreground, cls.keying_report = estimate_sequence(
            cls.sample["sign_frames"], cls.sample["hand_keypoints"]
        )
        cls.quality = keying_quality(
            cls.alpha,
            cls.foreground,
            cls.sample["hand_alpha_truth"],
            cls.sample["hand_contour_truth"],
        )
        cls.v1_frames, _ = render_sequence(
            cls.config,
            cls.main_frames,
            cls.alpha,
            cls.foreground,
            cls.timestamps,
        )
        cls.revisions = build_revision_configs(cls.config)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_fixed_seed_is_deterministic(self) -> None:
        second_dir = self.tmp_path / "sample_repeat"
        repeated = generate_sample(self.config, second_dir)
        manifest = json.loads(
            (self.tmp_path / "sample" / "sample_manifest.json").read_text(
                encoding="utf-8"
            )
        )
        repeated_manifest = json.loads(
            (second_dir / "sample_manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["files"], repeated_manifest["files"])
        self.assertTrue(
            np.array_equal(
                self.sample["hand_contour_truth"],
                repeated["hand_contour_truth"],
            )
        )

    def test_keying_truth_metrics(self) -> None:
        self.assertLess(self.quality["edge_alpha_mae"], 0.06)
        self.assertGreater(self.quality["alpha_iou_at_0_5"], 0.95)
        self.assertLess(self.quality["chroma_spill_ratio"], 0.03)
        self.assertTrue((self.tmp_path / "sample" / "hand_contour_truth.npy").exists())

    def test_window_geometry_clamps_to_frame(self) -> None:
        config = clone_config(self.config)
        config["segments"][0]["window"]["x"] = 9999
        config["segments"][0]["window"]["y"] = 9999
        geometry = window_geometry(config, config["segments"][0])
        self.assertTrue(geometry["within_frame"])
        self.assertGreater(geometry["position_deviation_px"], 0.0)
        x, y, width, height = geometry["bounds"]
        self.assertEqual(x + width, config["width"])
        self.assertEqual(y + height, config["height"])

    def test_local_rerender_matches_full_render(self) -> None:
        closure = dependency_closure(
            self.config, self.revisions["v2"], self.timestamps, len(self.timestamps)
        )
        self.assertEqual(closure["affected_ranges"], [[32, 58]])
        local, bundle = local_rerender(
            self.v1_frames,
            self.config,
            self.revisions["v2"],
            self.main_frames,
            self.alpha,
            self.foreground,
            self.timestamps,
            closure,
        )
        full, _ = render_sequence(
            self.revisions["v2"],
            self.main_frames,
            self.alpha,
            self.foreground,
            self.timestamps,
        )
        comparison = compare_sequences(local, full, closure["affected_frames"])
        self.assertTrue(comparison["consistent"])
        self.assertEqual(comparison["pixel_mismatch_count"], 0)
        self.assertTrue(bundle["metadata"]["unaffected_pixels_equal_previous"])

    def test_validation_reports_overlap_with_frame_range(self) -> None:
        config = clone_config(self.config)
        config["segments"][1]["start"] = 2.5
        report = validate_config(config, self.timestamps)
        overlaps = [
            issue for issue in report["issues"] if issue["code"] == "segment_overlap"
        ]
        self.assertTrue(overlaps)
        self.assertEqual(overlaps[0]["frame_range"], [25, 29])
        self.assertEqual(overlaps[0]["segment_ids"], [0, 1])

    def test_caption_out_of_segment_is_locatable(self) -> None:
        config = clone_config(self.config)
        config["captions"][0]["end_offset"] = 3.2
        report = validate_config(config, self.timestamps)
        issues = [
            issue
            for issue in report["issues"]
            if issue["code"] == "caption_out_of_segment"
        ]
        self.assertTrue(issues)
        self.assertEqual(issues[0]["segment_ids"], [0])
        self.assertEqual(issues[0]["frame_range"], [2, 31])

    def test_keyword_window_conflict_fraction(self) -> None:
        report = keyword_window_conflicts(self.config, self.timestamps)
        self.assertGreaterEqual(report["conflict_count"], 1)
        keyword_ids = {item["keyword_id"] for item in report["conflicts"]}
        self.assertIn("KW0", keyword_ids)
        for item in report["conflicts"]:
            expected = item["overlap_area_px"] / item["keyword_area_px"]
            self.assertAlmostEqual(item["overlap_fraction_of_keyword"], expected)
        revised = keyword_window_conflicts(self.revisions["v2"], self.timestamps)
        self.assertIn(
            "KW1", {item["keyword_id"] for item in revised["conflicts"]}
        )


if __name__ == "__main__":
    unittest.main()
