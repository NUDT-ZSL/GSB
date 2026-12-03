from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from elevator_acoustic.analysis import analyze_signal
from elevator_acoustic.config import default_config, validate_config
from elevator_acoustic.errors import BusinessError
from elevator_acoustic.generator import generate_scene, write_wav
from elevator_acoustic.pipeline import load_template_file, run_full


class ElevatorAcousticTests(unittest.TestCase):
    def test_generator_is_byte_deterministic(self) -> None:
        config = validate_config(default_config())
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            hashes = []
            for attempt in range(2):
                audio, truth = generate_scene(config, "medium")
                path = root / f"run_{attempt}.wav"
                write_wav(path, audio, config["sample_rate"])
                hashes.append(hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertEqual(truth["duration_samples"], len(audio))
            self.assertEqual(hashes[0], hashes[1])

    def test_default_pipeline_creates_timeline_and_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            result = run_full(None, root)
            summary = result["summary"]
            self.assertEqual(summary["event_count"], 4)
            self.assertEqual(summary["impact_event_count"], 1)
            self.assertEqual(summary["primary_noise_tier"], "medium")
            self.assertTrue((root / "results" / "event_timeline.json").exists())
            self.assertTrue((root / "results" / "impact_evidence.json").exists())
            evidence = json.loads(
                (root / "results" / "impact_evidence.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(evidence), 1)
            self.assertGreater(evidence[0]["confidence"], 0.7)
            self.assertGreater(evidence[0]["rhythm_evidence"]["repetition_count"], 2)
            report = json.loads(
                (root / "results" / "verification_report.json").read_text(encoding="utf-8")
            )
            self.assertIn("impact", report["trusted_noise_tiers_by_type"])
            for tier in ("low", "medium", "high"):
                self.assertIn(tier, report["trusted_noise_tiers_by_type"]["impact"])

    def test_business_error_codes_and_no_partial_results(self) -> None:
        config = validate_config(default_config())
        audio, truth = generate_scene(config, "medium")
        analysis = config["analysis"]

        bad_truth = dict(truth)
        bad_truth["sample_rate"] = 8_000
        with self.assertRaises(BusinessError) as sample_rate_error:
            analyze_signal(np.asarray(audio), 16_000, bad_truth, config["templates"], analysis)
        self.assertEqual(sample_rate_error.exception.code, "E_SAMPLE_RATE_MISMATCH")

        bad_truth = dict(truth)
        bad_truth["duration_samples"] = len(audio) - 1
        with self.assertRaises(BusinessError) as sample_count_error:
            analyze_signal(np.asarray(audio), 16_000, bad_truth, config["templates"], analysis)
        self.assertEqual(sample_count_error.exception.code, "E_TRUTH_SAMPLES_MISMATCH")

        short_analysis = dict(analysis)
        short_analysis["frame_length"] = len(audio) + 1
        with self.assertRaises(BusinessError) as frame_error:
            analyze_signal(np.asarray(audio), 16_000, truth, config["templates"], short_analysis)
        self.assertEqual(frame_error.exception.code, "E_FRAME_LONGER_THAN_CLIP")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            bad_config_path = root / "configs" / "short.json"
            bad_config_path.parent.mkdir(parents=True)
            payload = default_config()
            payload["duration_samples"] = 300
            payload["events"] = []
            payload["calibration_noise_tiers"] = ["medium"]
            bad_config_path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            with self.assertRaises(BusinessError) as run_error:
                run_full(bad_config_path, root)
            self.assertEqual(run_error.exception.code, "E_FRAME_LONGER_THAN_CLIP")
            self.assertFalse((root / "results").exists())

            missing_templates = root / "missing_templates.json"
            with self.assertRaises(BusinessError) as template_error:
                load_template_file(missing_templates)
            self.assertEqual(template_error.exception.code, "E_TEMPLATE_MISSING")

    def test_configuration_validation_rejects_bad_events(self) -> None:
        config = default_config()
        config["events"][0]["end_sample"] = config["events"][0]["start_sample"]
        with self.assertRaises(BusinessError) as error:
            validate_config(config)
        self.assertEqual(error.exception.code, "E_INVALID_CONFIG")


if __name__ == "__main__":
    unittest.main()
