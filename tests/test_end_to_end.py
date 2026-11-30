from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from aquaculture_acoustics.analysis import analyze_dataset
from aquaculture_acoustics.audio_io import read_wav, write_wav
from aquaculture_acoustics.synthetic import generate_dataset
from aquaculture_acoustics.validation import validate_dataset


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "default.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class PipelineEndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp_dir.name)
        cls.dataset = cls.root / "dataset"
        generate_dataset(cls.dataset, seed=20261201, scenario="nominal")
        cls.analysis = cls.root / "analysis"
        cls.run_report = analyze_dataset(cls.dataset, cls.analysis, CONFIG)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def test_known_events_and_feed_association(self) -> None:
        accepted = self.run_report["accepted_events"]
        self.assertEqual(len(accepted), 3)
        self.assertEqual(len(self.run_report["review_events"]), 1)
        self.assertEqual(
            self.run_report["review_events"][0]["review_codes"], ["AQ-R001"]
        )
        starts = [event["start_s"] for event in accepted]
        self.assertLess(abs(starts[0] - 8.45), 0.35)
        self.assertLess(abs(starts[1] - 19.45), 0.45)
        self.assertLess(abs(starts[2] - 32.35), 0.35)
        responses = {
            item["feed_id"]: item
            for item in self.run_report["feeding_response"]
        }
        self.assertEqual(responses["F-001"]["response_status"], "matched")
        self.assertEqual(responses["F-002"]["response_status"], "matched")
        self.assertEqual(responses["F-003"]["response_status"], "matched")
        self.assertEqual(responses["F-004"]["response_status"], "no_event")

    def test_masks_and_audio_are_aligned(self) -> None:
        channel = self.run_report["channels"][0]
        with np.load(self.analysis / "masks" / f"{channel['name']}.npz") as data:
            self.assertEqual(data["feed_mask"].shape, data["observed_mel"].shape)
            self.assertEqual(data["times"].size, data["feed_mask"].shape[1])
            self.assertEqual(data["harmonic_energy"].size, data["times"].size)
            self.assertTrue(
                np.all((data["feed_mask"] >= 0.0) & (data["feed_mask"] <= 1.0))
            )
        self.assertTrue(
            (self.analysis / "masks" / f"{channel['name']}_summary.csv").exists()
        )
        self.assertTrue(
            (self.analysis / "separated_audio" / f"{channel['name']}_feeding.wav").exists()
        )

    def test_validation_entry_passes(self) -> None:
        report = validate_dataset(
            self.dataset, self.root / "validation", CONFIG
        )
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["recall"], 1.0)
        self.assertLess(report["mean_boundary_error_s"], 0.25)
        self.assertGreater(
            report["separation"]["median_snr_improvement_db"], 1.0
        )
        self.assertTrue(
            report["single_channel_review_checks"][0]["routed_to_review"]
        )
        self.assertTrue(
            (self.root / "validation" / "validation_records.csv").exists()
        )

    def test_intensity_is_gain_invariant(self) -> None:
        scaled_dataset = self.root / "dataset_half_gain"
        shutil.copytree(self.dataset, scaled_dataset)
        wav_paths = (
            list((scaled_dataset / "recordings").glob("*.wav"))
            + list((scaled_dataset / "noise_refs").glob("*.wav"))
            + list((scaled_dataset / "ground_truth").glob("*.wav"))
        )
        for path in wav_paths:
            audio, sample_rate = read_wav(path)
            write_wav(path, audio * 0.5, sample_rate)
        scaled = analyze_dataset(
            scaled_dataset, self.root / "analysis_half_gain", CONFIG
        )
        base_events = self.run_report["accepted_events"]
        scaled_events = scaled["accepted_events"]
        self.assertEqual(len(base_events), len(scaled_events))
        for base, scaled_event in zip(base_events, scaled_events):
            self.assertLess(abs(base["start_s"] - scaled_event["start_s"]), 0.05)
            self.assertLess(abs(base["end_s"] - scaled_event["end_s"]), 0.05)
            self.assertLess(
                abs(base["intensity_index"] - scaled_event["intensity_index"]),
                0.05,
            )

    def test_synthetic_generation_is_deterministic(self) -> None:
        repeat = self.root / "dataset_repeat"
        generate_dataset(repeat, seed=20261201, scenario="nominal")
        relative_files = [
            "recordings/session.wav",
            "noise_refs/ch01_feeder.wav",
            "noise_refs/ch03_aerator.wav",
            "ground_truth/feeding_component.wav",
            "feeding_log.csv",
            "manifest.json",
            "truth.json",
        ]
        for relative in relative_files:
            self.assertEqual(
                _sha256(self.dataset / relative),
                _sha256(repeat / relative),
                relative,
            )


class DegradedPipelineTest(unittest.TestCase):
    def test_degraded_codes_keep_processing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            dataset = root / "dataset"
            generate_dataset(dataset, seed=20261201, scenario="degraded")
            run = analyze_dataset(dataset, root / "analysis", CONFIG)
            codes = set(run["business_codes"])
            self.assertIn("AQ-D001", codes)
            self.assertIn("AQ-D002", codes)
            self.assertIn("AQ-D003", codes)
            self.assertEqual(len(run["channels"]), 3)
            self.assertGreaterEqual(len(run["accepted_events"]), 3)
            self.assertTrue((root / "analysis" / "report.md").exists())
            missing = [
                warning
                for warning in run["warnings"]
                if warning["code"] == "AQ-D001"
                and warning["details"].get("channel") == "ch03"
            ]
            self.assertEqual(len(missing), 1)


if __name__ == "__main__":
    unittest.main()
