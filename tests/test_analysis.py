"""End-to-end acceptance tests for the deterministic acoustic analyzer."""

from __future__ import annotations

import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from generate_samples import generate_demo_batch, generate_validation_batch
from music_analyzer import load_archive, run_analysis


class AnalyzerAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._temporary = tempfile.TemporaryDirectory(prefix="instrument-analysis-")
        cls.root = Path(cls._temporary.name)
        cls.demo = generate_demo_batch(cls.root / "samples")
        cls.demo_dir = Path(cls.demo["batch_dir"])
        cls.demo_truth = json.loads(
            (cls.demo_dir / "truth.json").read_text(encoding="utf-8")
        )
        cls.full_output = cls.root / "archives-full"
        cls.full_result = run_analysis(
            cls.demo_dir, cls.full_output, force_full=True
        )
        cls.full_report = load_archive(cls.full_output / "demo_batch")
        cls.features = {
            item["note_id"]: item for item in cls.full_report["features"]
        }
        cls.pairs = {
            item["pair_id"]: item for item in cls.full_report["pair_comparisons"]
        }
        cls.validation = generate_validation_batch(cls.root / "samples")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._temporary.cleanup()

    def test_reference_harmonic_frequency_and_decay_errors(self) -> None:
        frequency_errors: list[float] = []
        tau_errors: list[float] = []
        reflections: list[float] = []
        for note_id, truth in self.demo_truth["notes"].items():
            feature = self.features[note_id]
            estimated = {
                row["harmonic"]: row
                for row in feature["harmonic_energy_distribution"]
            }
            for harmonic, expected_hz in enumerate(
                truth["harmonic_frequencies_hz"][:24], start=1
            ):
                self.assertIn(harmonic, estimated)
                frequency_errors.append(
                    abs(estimated[harmonic]["frequency_hz"] - expected_hz)
                )
            tau = feature["median_decay_time_constant_s"]
            self.assertIsNotNone(tau)
            tau_errors.append(
                abs(tau - truth["decay_tau_s"]) / truth["decay_tau_s"]
            )
            reflection = feature["mean_early_reflection_energy_ratio"]
            self.assertIsNotNone(reflection)
            reflections.append(reflection)
        self.assertLess(max(frequency_errors), 1.0)
        self.assertLess(max(tau_errors), 0.05)
        self.assertGreater(sum(reflections) / len(reflections), 0.001)

    def test_pair_attribution_matches_generated_scenarios(self) -> None:
        for pair_id, truth in self.demo_truth["pairs"].items():
            comparison = self.pairs[pair_id]
            expected = truth["expected_attribution"]
            actual = comparison["attribution"]["primary"]
            self.assertEqual(actual, expected, pair_id)
            if expected == "none":
                self.assertFalse(comparison["significant"], pair_id)
            if expected in {"bow", "bow+body"}:
                self.assertTrue(
                    comparison["attribution"]["bow_related"], pair_id
                )
            if expected in {"body", "bow+body"}:
                self.assertTrue(
                    comparison["attribution"]["body_related"], pair_id
                )
            if expected == "bow":
                self.assertFalse(
                    comparison["attribution"]["body_related"],
                    f"{pair_id} 纯弓法样本不得判为琴体变化",
                )

    def test_bad_inputs_report_each_error_and_keep_valid_notes(self) -> None:
        output = self.root / "archives-validation"
        result = run_analysis(
            self.validation["batch_dir"], output, force_full=True
        )
        report = load_archive(output / "validation_batch")
        codes = {error["code"] for error in report["validation"]["errors"]}
        self.assertEqual(result["status"], "partial")
        self.assertGreaterEqual(result["analyzed_note_count"], 4)
        self.assertEqual(result["valid_pair_count"], 1)
        self.assertIn("invalid_audio", codes)
        self.assertIn("annotation_out_of_bounds", codes)
        self.assertIn("missing_after_note", codes)
        self.assertIn("missing_pair_entry", codes)

    def test_csv_input_and_chinese_instrument_alias(self) -> None:
        batch = self.root / "csv_batch"
        (batch / "audio").mkdir(parents=True)
        notes = json.loads(
            (self.demo_dir / "notes.json").read_text(encoding="utf-8")
        )["notes"][:2]
        manifest = {
            "batch_id": "csv_batch",
            "expected_sample_rate": 48000,
            "expected_channels": 1,
            "audio_dir": "audio",
            "notes_file": "notes.csv",
            "pairs_file": "pairs.csv",
        }
        (batch / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        with (batch / "notes.csv").open(
            "w", encoding="utf-8", newline=""
        ) as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=[
                    "note_id",
                    "audio_file",
                    "start_sample",
                    "end_sample",
                    "pitch_hz",
                    "performer",
                    "instrument",
                    "pair_id",
                    "variant",
                ],
            )
            writer.writeheader()
            for note in notes:
                row = dict(note)
                row["audio_file"] = str(
                    (self.demo_dir / note["audio_file"]).resolve()
                )
                row["instrument"] = "二胡"
                writer.writerow(row)
        with (batch / "pairs.csv").open(
            "w", encoding="utf-8", newline=""
        ) as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=["pair_id", "before_note_id", "after_note_id"],
            )
            writer.writeheader()
            writer.writerow(
                {
                    "pair_id": notes[0]["pair_id"],
                    "before_note_id": notes[0]["note_id"],
                    "after_note_id": notes[1]["note_id"],
                }
            )
        output = self.root / "archives-csv"
        result = run_analysis(batch, output, force_full=True)
        self.assertEqual(result["analyzed_note_count"], 2)
        self.assertEqual(result["valid_pair_count"], 1)

    def test_incremental_note_revision_matches_full_recalculation(self) -> None:
        work_batch = self.root / "revision-note" / "demo_batch"
        shutil.copytree(self.demo_dir, work_batch)
        incremental_output = self.root / "archives-revision-note"
        run_analysis(work_batch, incremental_output, force_full=True)

        notes_path = work_batch / "notes.json"
        payload = json.loads(notes_path.read_text(encoding="utf-8"))
        target_id = "erhu_P1_control_before"
        target_note = next(
            note for note in payload["notes"] if note["note_id"] == target_id
        )
        target_note["end_sample"] = int(target_note["end_sample"]) - 960
        notes_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        result = run_analysis(
            work_batch, incremental_output, incremental=True
        )
        self.assertEqual(result["incremental"]["recomputed_notes"], [target_id])
        self.assertEqual(len(result["incremental"]["reused_notes"]), 41)
        self.assertEqual(
            result["incremental"]["recomputed_pairs"], ["pair_001"]
        )

        full_output = self.root / "archives-revision-full"
        run_analysis(work_batch, full_output, force_full=True)
        incremental_report = load_archive(
            incremental_output / "demo_batch"
        )
        full_report = load_archive(full_output / "demo_batch")
        self.assertEqual(
            incremental_report["features"], full_report["features"]
        )
        self.assertEqual(
            incremental_report["pair_comparisons"],
            full_report["pair_comparisons"],
        )
        self.assertEqual(
            incremental_report["offset_notes"], full_report["offset_notes"]
        )

    def test_pairing_revision_reuses_all_note_features(self) -> None:
        work_batch = self.root / "revision-pairs" / "demo_batch"
        shutil.copytree(self.demo_dir, work_batch)
        output = self.root / "archives-revision-pairs"
        run_analysis(work_batch, output, force_full=True)

        pairs_path = work_batch / "pairs.json"
        payload = json.loads(pairs_path.read_text(encoding="utf-8"))
        payload["pairs"] = [
            pair for pair in payload["pairs"] if pair["pair_id"] != "pair_001"
        ]
        pairs_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        result = run_analysis(work_batch, output, incremental=True)
        self.assertEqual(result["incremental"]["recomputed_notes"], [])
        self.assertEqual(len(result["incremental"]["reused_notes"]), 42)
        self.assertEqual(result["valid_pair_count"], 20)

    def test_tolerance_revision_reuses_all_note_features(self) -> None:
        work_batch = self.root / "revision-tolerance" / "demo_batch"
        shutil.copytree(self.demo_dir, work_batch)
        output = self.root / "archives-revision-tolerance"
        run_analysis(work_batch, output, force_full=True)

        config_path = self.root / "tolerance.json"
        config_path.write_text(
            json.dumps(
                {"tolerances": {"bow_noise_ratio_db": 99.0}},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        result = run_analysis(
            work_batch,
            output,
            config_path=config_path,
            incremental=True,
        )
        self.assertEqual(result["incremental"]["recomputed_notes"], [])
        self.assertEqual(len(result["incremental"]["reused_notes"]), 42)
        self.assertEqual(len(result["incremental"]["recomputed_pairs"]), 21)

    def test_archive_roundtrip(self) -> None:
        archive = load_archive(self.full_output / "demo_batch")
        self.assertEqual(archive["batch_id"], "demo_batch")
        self.assertEqual(len(archive["features"]), 42)
        self.assertEqual(len(archive["pair_comparisons"]), 21)
        for name in (
            "notes_features.json",
            "notes_features.csv",
            "pair_differences.json",
            "offset_notes.json",
            "batch_summary.json",
            "run_report.json",
            "archive_state.json",
        ):
            self.assertTrue(
                (self.full_output / "demo_batch" / name).is_file(), name
            )


if __name__ == "__main__":
    unittest.main()
