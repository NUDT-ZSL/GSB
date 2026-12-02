from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from road_inspection.io import load_sample
from road_inspection.pipeline import InspectionEngine
from road_inspection.report import ReportWriter
from road_inspection.sample import SEED, generate_sample
from road_inspection.stitching import stitch_frames
from road_inspection.types import AnalysisParameters
from road_inspection.validation import validate_result


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = PROJECT_ROOT / "data" / "acceptance_sample"


class AcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        generate_sample(SAMPLE_DIR, seed=SEED, force=True)
        cls.sample = load_sample(SAMPLE_DIR)
        cls.engine = InspectionEngine(cls.sample)
        cls.result = cls.engine.run_full()
        cls.validation = validate_result(cls.result, verify_recompute=True)

    def test_direction_and_confidence_truth(self) -> None:
        direction = self.validation["direction"]
        self.assertLessEqual(direction["valid_median_error_deg"], 8.0)
        self.assertLessEqual(direction["missing_crack_median_error_deg"], 12.0)
        confidence = self.validation["confidence_truth"]
        self.assertGreaterEqual(confidence["high_confidence_specificity"], 0.70)
        self.assertTrue(confidence["boundary_below_far_valid"])

    def test_boundary_gradient_continuity(self) -> None:
        boundary = self.validation["boundary_continuity"]
        self.assertGreaterEqual(boundary["median_jump_reduction_fraction"], 0.60)
        self.assertLess(boundary["after_mean_jump"], boundary["before_mean_jump"])

    def test_repair_marker_station_alignment(self) -> None:
        alignment = self.validation["station_alignment"]
        self.assertGreaterEqual(alignment["repair_mask_iou"], 0.999)
        self.assertLessEqual(
            alignment["max_station_alignment_error_m"],
            alignment["unfolded_resolution_m"] / 2.0 + 1.0e-9,
        )

    def test_local_and_full_recompute_are_identical(self) -> None:
        local = self.validation["local_recompute"]
        self.assertTrue(local["only_affected_frame_recomputed"])
        self.assertTrue(local["equivalent"])
        for entry in local["arrays"].values():
            self.assertTrue(entry["equal"])
            self.assertEqual(
                entry["local_recompute_sha256"],
                entry["full_recompute_sha256"],
            )

    def test_structured_report_written(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output_root = Path(directory)
            writer = ReportWriter(PROJECT_ROOT, output_root)
            report = writer.write(self.result, verify_recompute=False)
            self.assertTrue((output_root / "report.json").exists())
            self.assertTrue((output_root / "unfolded_repair_overlay.png").exists())
            self.assertTrue((output_root / "boundary_index.csv").exists())
            self.assertTrue((output_root / "frames" / "frame_001_fields.npz").exists())
            self.assertGreater(report["summary"]["repair_region_count"], 0)
            station_values = [
                mark["station_start_m"] for mark in report["repair_marks"]["marks"]
            ]
            self.assertGreaterEqual(min(station_values), 0.0)
            with np.load(output_root / "frames" / "frame_001_fields.npz") as fields:
                self.assertEqual(fields["angle"].shape, (160, 256))
                self.assertEqual(fields["confidence"].shape, (160, 256))

    def test_headless_entry_is_importable(self) -> None:
        import run

        self.assertTrue(callable(run.generate_headless_report))

    def test_station_gap_is_preserved_and_indexed(self) -> None:
        sample = load_sample(SAMPLE_DIR)
        for frame in sample.frames[4:]:
            frame.station_map = frame.station_map + 2.00
        unfolded = stitch_frames(sample, AnalysisParameters())
        self.assertGreater(np.count_nonzero(unfolded.gap_mask[0]), 0)
        source_records = [
            frame_index
            for frame_index in unfolded.source_frame_index[0]
            if frame_index >= 0
        ]
        self.assertEqual(
            len(source_records),
            unfolded.image.shape[1] - np.count_nonzero(unfolded.gap_mask[0]),
        )


if __name__ == "__main__":
    unittest.main()
