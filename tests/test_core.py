"""Core invariant tests for the deterministic repair pipeline."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from film_restorer.config import PROJECT_ROOT, load_config
from film_restorer.diagnostics import write_frame_query, write_timeline_svg
from film_restorer.generator import generate_sample
from film_restorer.incremental import run_incremental
from film_restorer.io_utils import all_file_hashes
from film_restorer.pipeline import run_pipeline


CONFIG = PROJECT_ROOT / "config" / "sample.json"


class CoreInvariantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="film_restorer_tests_")
        cls.root = Path(cls.temp.name)
        cls.data = cls.root / "data"
        cls.output = cls.root / "outputs"
        cls.config = load_config(CONFIG)
        generate_sample(CONFIG, cls.data)
        cls.run_result = run_pipeline(cls.data, cls.output, CONFIG)
        write_timeline_svg(cls.output / "diagnostic_timeline.svg", cls.run_result)
        write_frame_query(cls.output, 72, cls.run_result)
        cls.incremental = run_incremental(
            cls.run_result,
            cls.output,
            gap_id="G03",
            gain=0.82,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_01_generation_is_byte_deterministic(self) -> None:
        first = self.root / "repro_a"
        second = self.root / "repro_b"
        generate_sample(CONFIG, first)
        generate_sample(CONFIG, second)
        self.assertEqual(all_file_hashes(first), all_file_hashes(second))

    def test_02_flicker_estimates_match_embedded_truth(self) -> None:
        tolerances = self.config["tolerances"]
        for shot in self.run_result["shot_reports"]:
            self.assertLessEqual(
                shot["period_error_frames"], tolerances["period_frames"], shot["shot_id"]
            )
            self.assertLessEqual(
                shot["amplitude_error"], tolerances["amplitude_abs"], shot["shot_id"]
            )
            self.assertGreater(shot["frequency_confidence"], 0.95, shot["shot_id"])
            self.assertEqual(shot["status"], "PASS", shot["shot_id"])

    def test_03_pure_sine_is_suppressed(self) -> None:
        pure = [
            shot for shot in self.run_result["shot_reports"] if shot["pure_sine"]
        ]
        self.assertTrue(pure)
        for shot in pure:
            self.assertLessEqual(
                shot["after_flicker_amplitude"],
                shot["pure_sine_residual_threshold"],
            )
            self.assertTrue(shot["pure_sine_suppression_pass"])

    def test_04_audio_gap_and_pop_detection_matches_truth(self) -> None:
        audio = self.run_result["report"]["audio"]
        self.assertTrue(audio["gap_match"]["all_pass"])
        self.assertEqual(audio["gap_match"]["max_start_error"], 0)
        self.assertEqual(audio["gap_match"]["max_end_error"], 0)
        self.assertTrue(audio["pop_match"]["all_pass"])
        self.assertEqual(audio["pop_match"]["max_error"], 0)
        self.assertEqual(audio["gap_match"]["truth_count"], 5)
        self.assertEqual(audio["pop_match"]["truth_count"], 8)

    def test_05_anchor_fill_residual_list_hits_unfillable_gap(self) -> None:
        audio = self.run_result["report"]["audio"]
        self.assertTrue(audio["fill_reconciliation"]["all_pass"])
        self.assertEqual(audio["residual_gaps"][0]["gap_id"], "G02")
        self.assertIn("G02", audio["detected_unfillable_gap_ids"])
        self.assertEqual(audio["transient_max_shift_samples"], 0)
        self.assertTrue(audio["transient_no_drift_pass"])
        for check in audio["fill_reconciliation"]["checks"]:
            if check["expected_fillable"]:
                self.assertEqual(check["status"], "filled")
                self.assertEqual(check["anchor_error"], 0)

    def test_06_frame_map_matches_truth_exactly(self) -> None:
        frame_info = self.run_result["report"]["frame_map"]
        self.assertTrue(frame_info["compare_truth"]["all_pass"])
        self.assertEqual(
            frame_info["compare_truth"]["matched_frame_count"],
            frame_info["compare_truth"]["expected_frame_count"],
        )
        self.assertTrue(frame_info["av_sync"]["same_time_base"])
        self.assertTrue(frame_info["av_sync"]["frame_gap_check_pass"])
        self.assertTrue(frame_info["av_sync"]["frame_pop_check_pass"])

    def test_07_incremental_recompute_is_sample_exact(self) -> None:
        comparison = self.incremental["sample_comparison"]
        self.assertEqual(self.incremental["status"], "PASS")
        self.assertIsNone(comparison["first_divergence_sample"])
        self.assertIsNone(comparison["first_divergence_gap_id"])
        self.assertEqual(comparison["affected_max_abs_difference"], 0.0)
        self.assertEqual(comparison["untouched_vs_baseline_max_abs_difference"], 0.0)
        self.assertEqual(comparison["untouched_pcm_max_abs_difference"], 0)
        self.assertTrue(
            self.incremental["mapping_comparison"]["outside_affected_unchanged"]
        )

    def test_08_fill_candidate_arrays_have_gap_length(self) -> None:
        for result in self.run_result["fill_results"]:
            replacement = np.asarray(result["replacement"])
            self.assertEqual(replacement.size, int(result["length_samples"]))
            if result["status"] == "filled":
                self.assertGreater(float(np.sqrt(np.mean(replacement**2))), 0.0)
            else:
                self.assertEqual(float(np.max(np.abs(replacement))), 0.0)


if __name__ == "__main__":
    unittest.main()

