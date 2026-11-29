from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import numpy as np

from vocal_workbench.app import create_app
from vocal_workbench.generate import generate_sample
from vocal_workbench.service import WorkbenchError, WorkbenchService


class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.sample_dir = cls.root / "sample"
        generate_sample(cls.sample_dir)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def make_service(self, name: str) -> WorkbenchService:
        return WorkbenchService(
            root=self.root,
            sample_dir=self.sample_dir,
            db_path=self.root / f"{name}.sqlite3",
            output_dir=self.root / f"{name}-artifacts",
        )

    def test_initial_pipeline_meets_acceptance(self) -> None:
        service = self.make_service("initial")
        acceptance = service.report["acceptance"]
        self.assertEqual(service.pitch_analysis["pitch_comparison"]["violation_count"], 0)
        self.assertGreater(len(service.notes), 0)
        self.assertTrue(acceptance["all_voiced_frames_covered"])
        self.assertTrue(acceptance["notes_inside_vowel_intervals"])
        self.assertTrue(acceptance["silence_not_merged"])
        self.assertTrue(acceptance["corrected_pitch_within_tolerance"])
        self.assertTrue(acceptance["formant_shift_within_tolerance"])
        self.assertTrue(acceptance["phase_continuity_within_tolerance"])
        self.assertTrue(acceptance["stretch_within_upper_bound"])
        self.assertTrue(acceptance["uncorrected_ratio_is_one"])
        self.assertTrue(acceptance["uncorrected_gain_unchanged"])
        self.assertLessEqual(
            max(note["actual_ratio"] for note in service.notes),
            service.config["stretch_upper_bound"],
        )

    def test_incremental_update_matches_full_sample_by_sample(self) -> None:
        service = self.make_service("incremental")
        original_note = next(
            note for note in service.notes if note["note_id"] == "N01"
        )
        new_ratio = float(original_note["auto_correction_ratio"]) + 0.002
        result = service.update_note(
            "N01", {"correction_ratio": new_ratio}
        )
        incremental = result["incremental"]
        self.assertTrue(incremental["all_sample_match"])
        self.assertTrue(incremental["corrected_comparison"]["all_match"])
        self.assertTrue(incremental["stretched_comparison"]["all_match"])
        self.assertEqual(incremental["changed_notes"], ["N01"])
        self.assertEqual(
            incremental["affected_ranges"]["stretched_note_ranges"]["N01"],
            [
                service.notes[0]["output_start_sample"],
                service.notes[0]["output_end_sample"],
            ],
        )
        self.assertTrue(
            incremental["unaffected_corrected_region"]["prefix_preserved"]
        )
        self.assertTrue(
            incremental["unaffected_corrected_region"]["suffix_preserved"]
        )
        self.assertTrue(
            incremental["unaffected_stretched_region"]["prefix_preserved"]
        )
        self.assertTrue(
            incremental["unaffected_stretched_region"]["suffix_preserved"]
        )

    def test_invalid_parameter_does_not_write_state(self) -> None:
        service = self.make_service("invalid")
        before = json.dumps(service.store.load_notes(), sort_keys=True)
        with self.assertRaises(WorkbenchError) as context:
            service.update_note("N01", {"correction_ratio": -2.0})
        self.assertEqual(context.exception.code, 40006)
        after = json.dumps(service.store.load_notes(), sort_keys=True)
        self.assertEqual(before, after)
        with self.assertRaises(WorkbenchError) as context:
            service.update_note("missing-note", {"correction_ratio": 1.01})
        self.assertEqual(context.exception.code, 40401)

    def test_tampered_cached_segment_reports_first_divergence(self) -> None:
        service = self.make_service("divergence")
        n02 = next(note for note in service.notes if note["note_id"] == "N02")
        with sqlite3.connect(str(service.db_path)) as connection:
            row = connection.execute(
                "SELECT pcm FROM segments WHERE note_id = ? AND kind = 'corrected'",
                ("N02",),
            ).fetchone()
            pcm = np.frombuffer(row[0], dtype="<i2").copy()
            pcm[0] = int(pcm[0]) + 1234 if pcm[0] < 30000 else int(pcm[0]) - 1234
            connection.execute(
                "UPDATE segments SET pcm = ? WHERE note_id = ? AND kind = 'corrected'",
                (pcm.tobytes(), "N02"),
            )
        restarted = self.make_service("divergence")
        result = restarted.update_note(
            "N01", {"correction_ratio": float(service.notes[0]["auto_correction_ratio"])}
        )
        comparison = result["incremental"]["corrected_comparison"]
        self.assertFalse(comparison["all_match"])
        self.assertEqual(comparison["first_divergence_note_id"], "N02")
        self.assertEqual(
            comparison["first_divergence_sample"],
            int(n02["start_sample"]),
        )
        self.assertEqual(comparison["reason"], "sample_mismatch")

    def test_flask_endpoints_and_business_errors(self) -> None:
        service = self.make_service("api")
        client = create_app(service).test_client()
        response = client.get("/api/notes")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.get_json()["notes"]), len(service.notes))
        response = client.get("/api/notes/N01/diagnostics")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["ok"], True)
        response = client.post(
            "/api/notes/N01/correction",
            json={"correction_ratio": 1.01},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            response.get_json()["incremental"]["all_sample_match"]
        )
        response = client.post(
            "/api/notes/unknown/correction",
            json={"correction_ratio": 1.01},
        )
        self.assertEqual(response.status_code, 404)
        body = response.get_json()
        self.assertIsInstance(body["code"], int)
        self.assertIn("description", body)


if __name__ == "__main__":
    unittest.main()
