"""Acceptance-oriented tests for the segmented reduction operator."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

from milk_qc import (
    Markers,
    MilkQcError,
    Segment,
    compact_reduce,
    compare_reductions,
    generate_sample_batch,
    load_batch,
    load_config,
    reference_reduce,
    run_pipeline,
)


WORKSPACE = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = WORKSPACE / "config" / "default.json"
MARKERS = Markers(
    all_masked="ALL_MASKED_NOT_AVAILABLE",
    empty_segment="EMPTY_SEGMENT_NOT_AVAILABLE",
)


def make_segment(
    segment_id: str,
    values: list[float],
    mask: list[bool],
    order: int = 0,
) -> Segment:
    return Segment(
        segment_id=segment_id,
        values=np.asarray(values, dtype=np.float64),
        valid_mask=np.asarray(mask, dtype=np.bool_),
        order=order,
    )


class ReductionSemanticsTests(unittest.TestCase):
    def test_compact_reduction_matches_reference_for_mixed_and_singleton(self) -> None:
        segments = [
            make_segment("mixed", [3.0, 1000.0, 0.0001, 7.0], [True, False, True, True]),
            make_segment("single", [0.000123], [True], order=1),
        ]
        for segment in segments:
            compact = compact_reduce(segment, MARKERS)
            reference = reference_reduce(segment, MARKERS)
            comparison = compare_reductions(compact, reference, 1e-12)
            self.assertTrue(comparison["consistent"])
            self.assertEqual(compact["valid_count"], 3 if segment.segment_id == "mixed" else 1)
            self.assertEqual(compact["marker"], None)
            if segment.segment_id == "mixed":
                self.assertEqual(compact["max"], 7.0)
                self.assertEqual(compact["min"], 0.0001)
            else:
                self.assertEqual(compact["mean"], 0.000123)

    def test_all_masked_and_empty_use_distinct_nonzero_markers(self) -> None:
        all_masked = make_segment("masked", [0.0001, 12.0], [False, False])
        empty = make_segment("empty", [], [], order=1)
        compact_masked = compact_reduce(all_masked, MARKERS)
        compact_empty = compact_reduce(empty, MARKERS)
        reference_masked = reference_reduce(all_masked, MARKERS)
        reference_empty = reference_reduce(empty, MARKERS)

        self.assertEqual(compact_masked["status"], "all_masked")
        self.assertEqual(compact_masked["marker"], MARKERS.all_masked)
        self.assertIsNone(compact_masked["mean"])
        self.assertIsNone(compact_masked["max"])
        self.assertIsNone(compact_masked["min"])
        self.assertEqual(compact_empty["status"], "empty_segment")
        self.assertEqual(compact_empty["marker"], MARKERS.empty_segment)
        self.assertIsNone(compact_empty["mean"])
        self.assertNotEqual(MARKERS.all_masked, MARKERS.empty_segment)
        self.assertTrue(compare_reductions(compact_masked, reference_masked, 1e-12)["consistent"])
        self.assertTrue(compare_reductions(compact_empty, reference_empty, 1e-12)["consistent"])


class InputValidationTests(unittest.TestCase):
    def write_batch(self, directory: Path, segment: dict[str, object]) -> Path:
        path = directory / "batch.json"
        path.write_text(
            json.dumps({"batch_id": "test", "segments": [segment]}),
            encoding="utf-8",
        )
        return path

    def test_missing_mask_has_business_error_code(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = self.write_batch(Path(temporary), {"id": "s1", "values": [1.0, 2.0]})
            with self.assertRaises(MilkQcError) as raised:
                load_batch(path)
            self.assertEqual(raised.exception.code, "MILK-QA-1001")

    def test_short_mask_has_business_error_code(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = self.write_batch(
                Path(temporary),
                {"id": "s1", "values": [1.0, 2.0], "valid_mask": [True]},
            )
            with self.assertRaises(MilkQcError) as raised:
                load_batch(path)
            self.assertEqual(raised.exception.code, "MILK-QA-1002")
            self.assertEqual(raised.exception.details["missing_bits"], 1)

    def test_non_finite_reading_has_business_error_code(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "batch.json"
            path.write_text(
                '{"batch_id":"test","segments":['
                '{"id":"s1","values":[1.0,NaN],"valid_mask":[true,true]}]}',
                encoding="utf-8",
            )
            with self.assertRaises(MilkQcError) as raised:
                load_batch(path)
            self.assertEqual(raised.exception.code, "MILK-QA-1004")


class EndToEndTests(unittest.TestCase):
    def test_seeded_generation_and_pipeline_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_a = root / "detection_a.json"
            input_b = root / "detection_b.json"
            output_a = root / "outputs_a"
            output_b = root / "outputs_b"
            generate_sample_batch(20261207, input_a, long_segment_length=2048)
            generate_sample_batch(20261207, input_b, long_segment_length=2048)
            self.assertEqual(input_a.read_bytes(), input_b.read_bytes())

            base_config = load_config(DEFAULT_CONFIG)
            config_a = replace(
                base_config,
                input_path=input_a,
                output_dir=output_a,
                long_segment_length=2048,
            )
            config_b = replace(
                base_config,
                input_path=input_b,
                output_dir=output_b,
                long_segment_length=2048,
            )
            summary_a = run_pipeline(config_a)
            summary_b = run_pipeline(config_b)
            self.assertTrue(summary_a["all_segments_consistent"])
            self.assertEqual(
                summary_a["requires_recheck"], summary_b["requires_recheck"]
            )

            for name in summary_a["output_files"]:
                self.assertEqual(
                    (output_a / name).read_bytes(),
                    (output_b / name).read_bytes(),
                    msg=name,
                )

            report = json.loads((output_a / "report.json").read_text(encoding="utf-8"))
            self.assertTrue(report["acceptance"]["all_masked_marker_not_zero"])
            self.assertTrue(report["acceptance"]["empty_segment_marker_not_zero"])
            self.assertTrue(report["acceptance"]["compensated_error_within_threshold"])
            self.assertTrue(report["acceptance"]["compact_matches_reference"])
            self.assertTrue(report["acceptance"]["recheck_reasons_traceable"])
            self.assertTrue(report["recheck_decision"]["requires_recheck"])

            masked = [
                segment
                for segment in report["segment_reductions"]
                if segment["status"] == "all_masked"
            ]
            self.assertGreater(len(masked), 0)
            for segment in masked:
                self.assertEqual(segment["marker"], MARKERS.all_masked)
                self.assertIsNone(segment["mean"])
                self.assertIsNone(segment["max"])
                self.assertIsNone(segment["min"])

            low = next(
                segment
                for segment in report["segment_reductions"]
                if segment["segment_id"] == "seg_007_single_valid_low"
            )
            self.assertIsNone(low["marker"])
            self.assertEqual(low["mean"], 0.000123)
            self.assertLessEqual(
                report["error_report"]["max_relative_error"],
                report["error_report"]["threshold"],
            )

if __name__ == "__main__":
    unittest.main()
