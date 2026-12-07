"""End-to-end tests for determinism, diagnosis, ledger and rejection gates."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from guitar_diagnostics.diagnosis import diagnose_file
from guitar_diagnostics.endpoint import detect_endpoints
from guitar_diagnostics.generator import generate_all
from guitar_diagnostics.ledger import (
    append_diagnosis,
    build_recommendations,
    latest_events,
    read_ledger,
)
from guitar_diagnostics.verify import verify_workspace
from guitar_diagnostics.workspace import (
    initialize_workspace,
    load_annotations,
    load_rounds,
)


class WorkspaceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory(prefix="guitar_diag_test_")
        self.root = Path(self._temp.name)
        self.ws = initialize_workspace(self.root, seed=20261208)
        self.manifest = generate_all(self.ws, force=True)
        self.rounds = load_rounds(self.ws.rounds_path)
        self.annotations = load_annotations(self.ws.annotations_path)

    def tearDown(self) -> None:
        self._temp.cleanup()

    def _diagnose(self, recording_id: str) -> dict:
        return diagnose_file(
            self.ws,
            self.ws.wav_dir / f"{recording_id}.wav",
            self.ws.metadata_dir / f"{recording_id}.json",
            annotations=self.annotations,
        )


class TestGenerationAndDiagnosis(WorkspaceTestCase):
    def test_fixed_seed_is_byte_deterministic(self) -> None:
        wav_path = self.ws.wav_dir / "L01_R01_voicing_occluded.wav"
        meta_path = self.ws.metadata_dir / "L01_R01_voicing_occluded.json"
        original_wav = wav_path.read_bytes()
        original_meta = meta_path.read_bytes()
        manifest = generate_all(
            self.ws, force=True, compare_existing=True
        )
        self.assertEqual(self.manifest["recording_count"], 33)
        self.assertEqual(manifest["unchanged_on_recheck"], 33)
        self.assertEqual(original_wav, wav_path.read_bytes())
        self.assertEqual(original_meta, meta_path.read_bytes())
        self.assertEqual(original_wav[20:22], b"\x01\x00")  # PCM format tag
        self.assertEqual(original_wav[34:36], b"\x10\x00")  # 16 bits

    def test_diagnosis_uses_truth_and_never_overflows(self) -> None:
        result = self._diagnose("L01_R02_sequence_near_panel")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len(result["phones"]), 2)
        previous_end = -1
        for phone in result["phones"]:
            alignment = phone["alignment"]
            self.assertLessEqual(alignment["end_sample"], result["total_samples"])
            self.assertGreater(alignment["end_sample"], alignment["start_sample"])
            self.assertGreaterEqual(alignment["start_sample"], previous_end)
            previous_end = alignment["end_sample"]
            self.assertEqual(alignment["candidate_paths"], 2)
            self.assertIn("minimum_distinguishing_margin", phone["decision"])
            self.assertIn("largest_deviating_feature", phone["decision"])
            if phone["decision"]["status"] == "undecidable":
                self.assertIsNone(phone["decision"]["detected_side"])
                self.assertIsNone(phone["decision"]["confusion_category"])

    def test_full_acceptance_report(self) -> None:
        for recording in self.rounds["recordings"]:
            result = self._diagnose(recording["recording_id"])
            if result["status"] == "ok":
                append_diagnosis(self.ws, result)
        build_recommendations(self.ws, persist=True)
        report = verify_workspace(self.ws, persist=True)
        self.assertTrue(report["overall_passed"])
        self.assertEqual(
            report["classification"]["side_accuracy_on_judgeable"], 1.0
        )
        self.assertGreater(report["classification"]["undecidable_count"], 0)
        self.assertEqual(
            set(report["classification"]["category_coverage"]),
            {"voicing", "aspiration", "rounding", "front_back"},
        )
        self.assertEqual(
            report["alignment"]["monotonic_failure_count"], 0
        )
        self.assertEqual(report["alignment"]["overflow_failure_count"], 0)
        self.assertTrue(report["anomaly_rejection"]["all_expected_errors_observed"])
        self.assertFalse(report["anomaly_rejection"]["ledger_changed"])
        self.assertTrue(report["recommendation_manual_check"]["exact_match"])


class TestLedgerAndRecommendations(WorkspaceTestCase):
    def test_rediagnosis_appends_revision_and_is_not_double_counted(self) -> None:
        result = self._diagnose("L01_R01_aspiration_occluded")
        first = append_diagnosis(self.ws, result)
        second = append_diagnosis(self.ws, result)
        self.assertEqual(first["revision"], 1)
        self.assertEqual(second["revision"], 2)
        self.assertEqual(second["previous_record_id"], first["record_id"])
        self.assertTrue(second["is_rediagnosis"])
        events = read_ledger(self.ws.ledger_path)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["diagnosis"], result)
        self.assertEqual(latest_events(events)[0]["revision"], 2)

        changed_basis = copy.deepcopy(result)
        changed_basis["diagnosis_basis"]["min_distinguishing_margin"] = 0.13
        third = append_diagnosis(self.ws, changed_basis)
        self.assertEqual(third["revision"], 3)
        self.assertNotEqual(third["basis_hash"], second["basis_hash"])
        recommendations = build_recommendations(self.ws, persist=True)
        aspiration = next(
            row
            for row in recommendations["scopes"]["L01"]
            if row["pair_id"] == "aspiration_bs"
        )
        self.assertEqual(aspiration["occurrences"], 1)
        self.assertEqual(aspiration["confusion_frequency"], 1)

    def test_missing_annotation_is_uncalibrated_not_zero(self) -> None:
        result = self._diagnose("L02_R02_front_back_occluded")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["phones"][0]["annotation"]["status"], "uncalibrated")
        append_diagnosis(self.ws, result)
        recommendations = build_recommendations(self.ws, persist=True)
        row = next(
            item
            for item in recommendations["scopes"]["L02"]
            if item["pair_id"] == "fronting_qh"
        )
        self.assertEqual(row["occurrences"], 1)
        self.assertEqual(row["uncalibrated_occurrences"], 1)
        self.assertEqual(row["calibration_status"], "uncalibrated")
        self.assertFalse(row["ranking_eligible"])


class TestRejectionGates(WorkspaceTestCase):
    def test_invalid_metadata_is_rejected_without_ledger_write(self) -> None:
        baseline = len(read_ledger(self.ws.ledger_path))
        result = self._diagnose("L01_R01_voicing_occluded")
        self.assertEqual(result["status"], "ok")
        metadata_path = self.ws.metadata_dir / "L01_R01_voicing_occluded.json"
        wav_path = self.ws.wav_dir / "L01_R01_voicing_occluded.wav"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))

        malformed = copy.deepcopy(metadata)
        malformed["render_trace"]["formant_interpolation"][0][
            "index_bounds"
        ] = [0, 999999]
        with tempfile.TemporaryDirectory() as temp_dir:
            bad_meta = Path(temp_dir) / metadata_path.name
            bad_meta.write_text(json.dumps(malformed), encoding="utf-8")
            rejected = diagnose_file(self.ws, wav_path, bad_meta)
            self.assertEqual(rejected["status"], "rejected")
            self.assertIn(
                "INTERPOLATION_OUT_OF_BOUNDS",
                {issue["code"] for issue in rejected["errors"]},
            )
            self.assertEqual(len(read_ledger(self.ws.ledger_path)), baseline)

    def test_endpoint_edge_cases_have_locatable_codes(self) -> None:
        sample_rate = 16000
        no_speech = detect_endpoints(np.zeros(16000, dtype=np.int16), sample_rate)
        self.assertEqual(no_speech.status, "error")
        self.assertIn(
            "NO_VALID_SEGMENT",
            {issue["code"] for issue in no_speech.issues},
        )

        short_audio = np.zeros(9000, dtype=np.int16)
        short_audio[2000:2700] = (
            np.sin(np.arange(700) * 2.0 * np.pi * 180.0 / sample_rate) * 9000
        ).astype(np.int16)
        short = detect_endpoints(short_audio, sample_rate)
        self.assertIn("SHORT_SEGMENT", {issue["code"] for issue in short.issues})

        excessive_audio = np.zeros(18000, dtype=np.int16)
        excessive_audio[1500:4600] = (
            np.sin(np.arange(3100) * 2.0 * np.pi * 180.0 / sample_rate) * 9000
        ).astype(np.int16)
        excessive = detect_endpoints(excessive_audio, sample_rate)
        self.assertIn(
            "EXCESSIVE_SILENCE",
            {issue["code"] for issue in excessive.issues},
        )
        for issue in (
            no_speech.issues + short.issues + excessive.issues
        ):
            self.assertIn("location", issue)
        for segment in short.valid_segments:
            self.assertGreaterEqual(segment["duration_samples"], 0)


if __name__ == "__main__":
    unittest.main()

