"""End-to-end acceptance tests for the segmented softmax audit kernel."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from segmented_softmax import (
    generate_sample,
    load_config,
    reference_softmax_fp32,
    run_segmented_softmax,
    segment_ranges,
)
from segmented_softmax.config import ConfigError
from segmented_softmax.report import (
    build_report,
    matrix_digest,
    write_report,
)
from segmented_softmax.switcher import (
    switch_segment_length,
    validate_new_segment_length,
)
from segmented_softmax.verify import verify_report_data


class SegmentedSoftmaxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_config("configs/default.json")
        cls.matrix, cls.metadata = generate_sample(cls.config)

    def test_segment_boundaries_are_strict_and_cover_rows(self) -> None:
        columns = int(self.config["feature_shape"]["columns"])
        for length in (1, 2, 3, 5, 7, columns):
            ranges = segment_ranges(columns, length)
            self.assertEqual(ranges[0][0], 0)
            self.assertEqual(ranges[-1][1], columns)
            for index, (start, end) in enumerate(ranges):
                self.assertEqual(start, ranges[index - 1][1] if index else 0)
                if index < len(ranges) - 1:
                    self.assertEqual(end - start, length)
                else:
                    self.assertLessEqual(end - start, length)

    def test_segment_ledger_and_probabilities_are_stable(self) -> None:
        for length in self.config["segment_lengths"]:
            run = run_segmented_softmax(self.matrix, int(length), self.config)
            probabilities = np.asarray(run["probabilities"])
            self.assertTrue(run["all_probabilities_finite"])
            self.assertTrue(run["all_rows_have_nonzero_probability"])
            self.assertTrue(np.all(np.isfinite(probabilities)))
            self.assertTrue(np.all(np.sum(probabilities, axis=1) > 0.0))
            self.assertTrue(
                np.allclose(np.sum(probabilities, axis=1), 1.0, atol=1e-12)
            )
            for row in run["row_ledger"]:
                self.assertEqual(
                    [list(item) for item in row["segment_boundaries"]],
                    [
                        [start, end] for start, end in segment_ranges(16, length)
                    ],
                )
                self.assertEqual(
                    len(row["segments"]),
                    len(segment_ranges(16, length)),
                )

    def test_independent_fp32_reference_matches_every_length(self) -> None:
        for length in self.config["segment_lengths"]:
            run = run_segmented_softmax(self.matrix, int(length), self.config)
            reference = reference_softmax_fp32(
                self.matrix,
                np.asarray(run["probabilities"]),
                self.config,
            )
            self.assertTrue(reference["within_tolerance"])
            self.assertEqual(reference["mismatched_time_indices"], [])
            self.assertLess(
                reference["max_absolute_error"],
                self.config["tolerance"]["absolute"],
            )

    def test_extreme_rows_exercise_overflow_and_underflow(self) -> None:
        run = run_segmented_softmax(
            self.matrix,
            int(self.config["primary_segment_length"]),
            self.config,
        )
        saturation = run["saturation"]
        self.assertGreater(saturation["overflow_count"], 0)
        self.assertGreater(saturation["underflow_count"], 0)

        overflow_events = [
            event
            for event in saturation["positions"]
            if event["cause"] == "overflow"
        ]
        underflow_events = [
            event
            for event in saturation["positions"]
            if event["cause"] == "underflow"
        ]
        self.assertTrue(overflow_events)
        self.assertTrue(underflow_events)
        max_finite = self.config["overflow_policy"]["max_finite"]
        min_subnormal = self.config["overflow_policy"]["min_subnormal"]
        self.assertGreater(
            max(event["raw_value"] for event in overflow_events), max_finite
        )
        self.assertLess(
            min(event["raw_value"] for event in underflow_events),
            min_subnormal,
        )
        self.assertTrue(
            all(
                event["saturated_value"] == max_finite
                for event in overflow_events
            )
        )
        self.assertTrue(
            all(
                event["saturated_value"] == min_subnormal
                for event in underflow_events
            )
        )

    def test_nan_rows_are_masked_and_all_invalid_row_is_uniform(self) -> None:
        run = run_segmented_softmax(
            self.matrix,
            int(self.config["primary_segment_length"]),
            self.config,
        )
        nan_row = run["row_ledger"][3]
        all_invalid_row = run["row_ledger"][6]
        self.assertEqual(nan_row["invalid_positions"], [2, 7, 11])
        self.assertEqual(
            [nan_row["probabilities"][index] for index in (2, 7, 11)],
            [0.0, 0.0, 0.0],
        )
        self.assertTrue(nan_row["all_probabilities_finite"])
        self.assertTrue(nan_row["no_all_zero_probabilities"])
        self.assertTrue(all_invalid_row["all_invalid"])
        self.assertTrue(all_invalid_row["all_probabilities_finite"])
        self.assertTrue(all_invalid_row["no_all_zero_probabilities"])
        expected = 1.0 / self.matrix.shape[1]
        self.assertTrue(
            all(
                abs(value - expected) <= 1e-12
                for value in all_invalid_row["probabilities"]
            )
        )

    def test_seed_reproduces_same_matrix_and_digest(self) -> None:
        second_matrix, second_metadata = generate_sample(self.config)
        self.assertTrue(
            np.allclose(
                self.matrix,
                second_matrix,
                rtol=0.0,
                atol=0.0,
                equal_nan=True,
            )
        )
        self.assertEqual(self.metadata, second_metadata)
        self.assertEqual(
            matrix_digest(self.matrix), matrix_digest(second_matrix)
        )

    def test_cross_segment_probabilities_are_identical_within_tolerance(
        self,
    ) -> None:
        report = build_report(self.config, self.matrix, self.metadata)
        consistency = report["cross_config_consistency"]
        self.assertTrue(consistency["all_within_tolerance"])
        self.assertEqual(consistency["difference_items"], [])
        self.assertLess(
            consistency["max_absolute_difference"],
            self.config["tolerance"]["absolute"],
        )
        self.assertTrue(report["acceptance"]["overall_pass"])

    def test_report_round_trip_and_field_verification(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "report.json"
            report = build_report(self.config)
            write_report(report, path)
            text = path.read_text(encoding="utf-8")

            def reject_nonfinite_constant(value: str) -> None:
                raise ValueError(f"non-finite JSON constant: {value}")

            loaded = json.loads(
                text, parse_constant=reject_nonfinite_constant
            )
            verification = verify_report_data(loaded)
            self.assertTrue(verification["valid"])
            self.assertEqual(verification["difference_count"], 0)
            self.assertGreater(verification["leaf_fields_checked"], 9000)

    def test_config_switch_validates_and_reruns(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            config_path = Path(temporary) / "config.json"
            report_path = Path(temporary) / "report.json"
            diff_path = Path(temporary) / "diff.json"
            config_path.write_text(
                json.dumps(self.config, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            write_report(
                build_report(load_config(config_path)),
                report_path,
            )

            difference = switch_segment_length(
                config_path,
                3,
                report_path,
                diff_path,
            )
            self.assertTrue(difference["all_probabilities_within_tolerance"])
            self.assertTrue(difference["rerun_report_overall_pass"])
            self.assertEqual(
                difference["result_differences"]["difference_items"], []
            )
            updated = load_config(config_path)
            self.assertEqual(updated["primary_segment_length"], 3)
            self.assertIn(3, updated["segment_lengths"])
            self.assertEqual(
                [
                    item["field"]
                    for item in difference["config_differences"]
                ],
                ["primary_segment_length", "segment_lengths"],
            )
            self.assertTrue(diff_path.exists())

    def test_config_switch_rejects_invalid_lengths_without_writing(self) -> None:
        config = copy.deepcopy(self.config)
        with self.assertRaises(ConfigError):
            validate_new_segment_length(config, 0)
        with self.assertRaises(ConfigError):
            validate_new_segment_length(config, 17)
        with self.assertRaises(ConfigError):
            validate_new_segment_length(config, True)

    def test_reference_reports_mismatched_time_indices(self) -> None:
        run = run_segmented_softmax(
            self.matrix,
            int(self.config["primary_segment_length"]),
            self.config,
        )
        probabilities = np.asarray(run["probabilities"], dtype=np.float64)
        probabilities[2, 0] += 1.0
        reference = reference_softmax_fp32(
            self.matrix, probabilities, self.config
        )
        self.assertFalse(reference["within_tolerance"])
        self.assertIn(2, reference["mismatched_time_indices"])


if __name__ == "__main__":
    unittest.main()
