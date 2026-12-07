"""Unit tests for manifest anomaly handling and time-grid alignment."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from proofing_analyzer.config import LoaderConfig
from proofing_analyzer.loader import load_frame_sequence


class LoaderTests(unittest.TestCase):
    def test_missing_duplicate_and_regression_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = {
                "batch_id": "L001",
                "frames": [
                    {
                        "frame_index": 0,
                        "timestamp": "2026-12-08T05:00:00+08:00",
                        "path": "frames/0.png",
                    },
                    {
                        "frame_index": 1,
                        "timestamp": "2026-12-08T05:00:10+08:00",
                        "path": "frames/1.png",
                    },
                    {
                        "frame_index": 2,
                        "timestamp": "2026-12-08T05:00:20+08:00",
                        "path": "frames/2.png",
                    },
                    {
                        "frame_index": 2,
                        "timestamp": "2026-12-08T05:00:21+08:00",
                        "path": "frames/2_duplicate.png",
                    },
                    {
                        "frame_index": 3,
                        "timestamp": "2026-12-08T05:00:15+08:00",
                        "path": "frames/3_regressed.png",
                    },
                    {
                        "frame_index": 5,
                        "timestamp": "2026-12-08T05:00:40+08:00",
                        "path": "frames/5.png",
                    },
                ],
            }
            (root / "manifest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )
            result = load_frame_sequence(
                root / "manifest.json",
                LoaderConfig(
                    expected_interval_s=10.0,
                    min_interval_s=8.0,
                    max_interval_s=12.0,
                    max_nearest_gap_s=20.0,
                ),
            )
            batch = result.batches[0]
            codes = {warning["code"] for warning in batch.warnings}
            self.assertIn("duplicate_frame_index", codes)
            self.assertIn("timestamp_regression", codes)
            self.assertIn("missing_frames", codes)
            self.assertIn("nearest_frame_alignment", codes)
            self.assertEqual(batch.summary["duplicate_frame_indexes"], 1)
            self.assertEqual(batch.summary["timestamp_regressions"], 1)
            self.assertGreaterEqual(batch.summary["missing_frames"], 1)
            self.assertEqual(len(batch.frames), 5)
            # The regressed frame is not used; grid points are filled from nearest valid frames.
            self.assertTrue(any(frame["is_filled"] for frame in [f.to_dict() for f in batch.frames]))
            self.assertEqual(batch.frames[0].source_frame_index, 0)
            self.assertEqual(batch.frames[2].source_frame_index, 2)

    def test_clean_sequence_is_exact_grid(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            frames = [
                {
                    "frame_index": index,
                    "timestamp": f"2026-12-08T05:00:{index * 10:02d}+08:00",
                    "path": f"frames/{index}.png",
                }
                for index in range(6)
            ]
            (root / "manifest.json").write_text(
                json.dumps({"batch_id": "C001", "frames": frames}),
                encoding="utf-8",
            )
            result = load_frame_sequence(
                root / "manifest.json",
                LoaderConfig(expected_interval_s=10.0, min_interval_s=9.0, max_interval_s=11.0),
            )
            batch = result.batches[0]
            self.assertEqual(len(batch.frames), 6)
            self.assertEqual(batch.summary["missing_frames"], 0)
            self.assertEqual(batch.summary["nearest_filled_points"], 0)
            self.assertTrue(all(frame.alignment == "exact" for frame in batch.frames))


if __name__ == "__main__":
    unittest.main()
