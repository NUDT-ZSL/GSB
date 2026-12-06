from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from oral_history.audio import read_wav
from oral_history.config import DEFAULT_CONFIG, apply_overrides, deep_merge
from oral_history.detector import detect_round_pulses
from oral_history.errors import BusinessError
from oral_history.generator import generate_dataset, write_default_config
from oral_history.pipeline import process_dataset
from oral_history.records import load_turn_records


class OralHistoryAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir_context = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp_dir_context.name)
        cls.data_dir = cls.root / "data"
        cls.config_path = cls.root / "config.json"
        cls.seed = 424242
        cls.manifest = generate_dataset(
            cls.data_dir,
            seed=cls.seed,
            file_count=2,
            sample_rate=16000,
        )
        cls.config = write_default_config(cls.config_path)
        cls.full_output = cls.root / "full"
        cls.full_state = process_dataset(
            cls.data_dir,
            cls.config,
            cls.full_output,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir_context.cleanup()

    def test_01_corpus_manifest_and_turn_coverage(self) -> None:
        self.assertEqual(self.manifest["file_count"], 2)
        self.assertEqual(len(self.manifest["recordings"]), 2)
        for item in self.manifest["recordings"]:
            recording = read_wav(self.data_dir / item["recording"])
            rounds = load_turn_records(self.data_dir / item["turns"], recording)
            self.assertEqual(rounds[0]["start_sample"], 0)
            self.assertEqual(rounds[-1]["end_sample"], recording.frame_count)
            for previous, current in zip(rounds, rounds[1:]):
                self.assertEqual(previous["end_sample"], current["start_sample"])

    def test_02_full_pipeline_quality_acceptance(self) -> None:
        self.assertEqual(self.full_state["exit_code"], 0)
        self.assertTrue(all(item["status"] == "ok" for item in self.full_state["files"]))
        sample_rate = self.full_state["files"][0]["audio"]["sample_rate"]
        tolerance_samples = int(
            round(self.config["quality"]["boundary_tolerance_ms"] * sample_rate / 1000.0)
        )
        total_truth = 0
        total_hits = 0
        for file_result in self.full_state["files"]:
            pulse_comparison = file_result["pulse_comparison"]
            cue_comparison = file_result["cue_comparison"]
            self.assertIsNotNone(pulse_comparison)
            self.assertIsNotNone(cue_comparison)
            total_truth += pulse_comparison["truth_count"]
            total_hits += pulse_comparison["hit_count"]
            self.assertEqual(pulse_comparison["false_alarm_count"], 0)
            self.assertGreaterEqual(
                pulse_comparison["recall"],
                self.config["quality"]["min_detection_hit_rate"],
            )
            self.assertEqual(cue_comparison["missing_count"], 0)
            self.assertEqual(cue_comparison["extra_count"], 0)
            self.assertLessEqual(
                cue_comparison["max_abs_boundary_bias_samples"],
                tolerance_samples,
            )
            for round_result in file_result["rounds"]:
                error = round_result["initial_snr"].get("snr_truth_error_db")
                if error is not None:
                    self.assertLessEqual(abs(error), 1e-9)
                for interval in round_result["detection"]["intervals"]:
                    self.assertIn(
                        interval["selected_method"],
                        {
                            "neighborhood_linear_interpolation",
                            "two_sided_linear_prediction",
                        },
                    )
                    self.assertGreater(interval["residual_mean_energy"], 0)
                    self.assertLessEqual(
                        interval["start_sample"],
                        round_result["end_sample"],
                    )
                    self.assertLessEqual(
                        interval["end_sample"],
                        round_result["end_sample"],
                    )
        self.assertGreater(total_truth, 0)
        self.assertEqual(total_hits, total_truth)
        diagnostics_index = self.full_output / "diagnostics" / "index.html"
        self.assertTrue(diagnostics_index.exists())
        diagnostics_json = self.full_output / "diagnostics" / "diagnostics.json"
        self.assertTrue(diagnostics_json.exists())
        self.assertTrue((self.full_output / "round_samples.csv").exists())
        self.assertTrue((self.full_output / "quality_ledger.csv").exists())
        self.assertTrue((self.full_output / "repaired").exists())

    def test_03_incremental_reuse_and_full_consistency(self) -> None:
        incremental_output = self.root / "incremental"
        incremental_config = apply_overrides(
            copy.deepcopy(self.config),
            ["detector.energy_ratio_threshold=1000.0"],
        )
        incremental_state = process_dataset(
            self.data_dir,
            incremental_config,
            incremental_output,
            previous_result=self.full_state,
            previous_result_path=self.full_output / "result.json",
            verify_full=True,
        )
        self.assertGreater(
            incremental_state["summary"]["rounds_reused"],
            0,
        )
        self.assertGreater(
            incremental_state["summary"]["rounds_recomputed"],
            0,
        )
        self.assertEqual(incremental_state["summary"]["consistency_failed"], 0)
        for file_result in incremental_state["files"]:
            consistency = file_result["incremental_full_consistency"]
            self.assertTrue(consistency["all_equal"])
            self.assertIsNone(consistency["audio"]["first_mismatch"])
            self.assertIsNone(consistency["cues"]["first_mismatch"])
        index_text = (incremental_output / "diagnostics" / "index.html").read_text(encoding="utf-8")
        self.assertIn("未达标", index_text)
        self.assertIn("tr class=\"failed\"", index_text)

    def test_04_unsupported_sample_rate_has_parameter_exit_code(self) -> None:
        rate_dir = self.root / "rate8"
        generate_dataset(rate_dir, seed=self.seed, file_count=1, sample_rate=8000)
        config = deep_merge(copy.deepcopy(DEFAULT_CONFIG), {"audio": {"allowed_sample_rates": [16000]}})
        state = process_dataset(rate_dir, config, self.root / "rate8-output")
        self.assertEqual(state["exit_code"], 2)
        self.assertEqual(state["files"][0]["errors"][0]["code"], "E1001_UNSUPPORTED_AUDIO_FORMAT")
        self.assertEqual(state["files"][0]["errors"][0]["category"], "parameter")

    def test_05_turn_coverage_mismatch_has_data_exit_code(self) -> None:
        recording = read_wav(self.data_dir / "interview_001.wav")
        turns_payload = json.loads(
            (self.data_dir / "interview_001.turns.json").read_text(encoding="utf-8")
        )
        turns_payload["turns"][1]["start_time_sec"] += 0.01
        broken_path = self.root / "broken.turns.json"
        broken_path.write_text(json.dumps(turns_payload), encoding="utf-8")
        with self.assertRaises(BusinessError) as caught:
            load_turn_records(broken_path, recording)
        self.assertEqual(caught.exception.code, "E2001_TURN_COVERAGE_MISMATCH")
        self.assertEqual(caught.exception.exit_code, 3)

    def test_06_degenerate_detector_has_parameter_exit_code(self) -> None:
        recording = read_wav(self.data_dir / "interview_001.wav")
        rounds = load_turn_records(self.data_dir / "interview_001.turns.json", recording)
        config = apply_overrides(
            copy.deepcopy(self.config),
            [
                "detector.energy_ratio_threshold=0.01",
                "detector.zero_crossing_density_threshold=0",
                "detector.min_peak_amplitude=1",
            ],
        )
        with self.assertRaises(BusinessError) as caught:
            detect_round_pulses(
                recording.mono(),
                recording.sample_rate,
                rounds[0]["start_sample"],
                rounds[0]["end_sample"],
                config,
                round_id=rounds[0]["round_id"],
            )
        self.assertEqual(caught.exception.code, "E1003_DETECTOR_ALL_SAMPLES")
        self.assertEqual(caught.exception.exit_code, 2)
        self.assertEqual(caught.exception.details["coverage_ratio"], 1.0)


if __name__ == "__main__":
    unittest.main()
