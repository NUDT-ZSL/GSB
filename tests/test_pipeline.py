"""Regression tests for the offline analysis and acceptance pipeline."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from guitar_analysis.analysis import run_analysis
from guitar_analysis.dataset import load_dataset
from guitar_analysis.evaluation import evaluate_all


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"


class AnalysisPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.analysis = run_analysis(DATA_DIR)
        cls.dataset = load_dataset(DATA_DIR)
        cls.evaluation = evaluate_all(cls.analysis, cls.dataset.truth)
        cls.guitars = {
            guitar["guitar_id"]: guitar for guitar in cls.analysis["guitars"]
        }

    def test_synthetic_accuracy_passes_known_truth(self) -> None:
        accuracy = self.evaluation["synthetic_accuracy"]
        self.assertTrue(accuracy["passed"])
        self.assertEqual(accuracy["exceeded_notes"], [])
        self.assertLessEqual(
            accuracy["metrics"]["pitch_cents_error"]["max_abs"], 3.0
        )
        self.assertLessEqual(
            accuracy["metrics"]["formant_hz_error_all_ranks"]["max_abs"], 18.0
        )
        self.assertLessEqual(
            accuracy["metrics"]["harmonic_decay_db_per_harmonic_error"]["max_abs"],
            1.5,
        )

    def test_pair_direction_and_material_control(self) -> None:
        pairs = self.evaluation["paired_validation"]
        self.assertTrue(pairs["passed"])
        pair = pairs["pairs"][0]
        self.assertTrue(pair["attribution_matches"])
        self.assertTrue(pair["recommendations_match_expected_direction"])
        for direction_match in pair["formant_direction_matches"]:
            self.assertTrue(direction_match["passes"])
        material = pairs["material_control_checks"][0]
        self.assertTrue(material["passes"])
        self.assertTrue(material["no_carving_attribution"])
        self.assertEqual(material["low_formant_directions"], ["down", "down"])

    def test_carving_and_material_are_separated(self) -> None:
        self.assertEqual(
            self.guitars["G-001"]["status_counts"], {"carving": 6}
        )
        self.assertEqual(
            self.guitars["G-002-moist"]["status_counts"], {"material": 6}
        )
        combined_counts = self.guitars["G-003-combined"]["status_counts"]
        self.assertEqual(set(combined_counts), {"combined"})
        self.assertEqual(combined_counts["combined"], 6)
        self.assertEqual(
            self.guitars["G-001-pre"]["status_counts"], {"review": 6}
        )
        for note in self.guitars["G-001"]["notes"]:
            self.assertTrue(note["suggestions"])
            self.assertTrue(
                all(
                    item["expected_formant_shift_direction"] == "down"
                    for item in note["suggestions"]
                    if item["in_carving_worklist"]
                )
            )
        for note in self.guitars["G-003-combined"]["notes"]:
            contribution = note["diagnosis"]["contribution"]
            self.assertLess(
                contribution["carving_pct_range"][0],
                contribution["carving_pct_range"][1],
            )
            self.assertLess(
                contribution["material_pct_range"][0],
                contribution["material_pct_range"][1],
            )

    def test_frames_have_explicit_null_for_unvoiced_values(self) -> None:
        for guitar in self.analysis["guitars"]:
            for note in guitar.get("notes", []):
                self.assertIn("frames", note)
                for frame in note["frames"]:
                    self.assertIn("f0_hz", frame)
                    self.assertIn("cents_from_target", frame)
                    if not frame["voiced"]:
                        self.assertIsNone(frame["f0_hz"])
                        self.assertIsNone(frame["cents_from_target"])

    def test_unstable_segments_are_marked(self) -> None:
        edge = self.guitars["G-EDGE"]
        unstable_note = next(
            note for note in edge["notes"] if note["note_id"] == "E-UNSTABLE"
        )
        self.assertTrue(unstable_note["unstable_segments"])
        marked = [frame for frame in unstable_note["frames"] if frame["unstable"]]
        self.assertGreater(len(marked), 0)
        self.assertGreater(
            max(
                frame["frame_jump_cents"]
                for frame in marked
                if frame["frame_jump_cents"] is not None
            ),
            unstable_note["unstable_jump_threshold_cents"],
        )

    def test_business_codes_and_skip_reasons(self) -> None:
        codes = {
            item["code"] for item in self.analysis["skipped_notes"]
        }
        self.assertEqual(
            codes,
            {"GDA-E001", "GDA-E002", "GDA-E003", "GDA-E004", "GDA-E006"},
        )
        for item in self.analysis["skipped_notes"]:
            self.assertTrue(item["message"])
            self.assertTrue(item["detail"])
            self.assertTrue(item["stage"])

    def test_registers_and_feature_records_are_present(self) -> None:
        guitar = self.guitars["G-001"]
        self.assertEqual(set(guitar["registers"]), {"low", "mid", "high"})
        feature = guitar["feature_record"]
        self.assertAlmostEqual(feature["panel_thickness_mm"], 2.72, places=6)
        self.assertAlmostEqual(
            feature["reference_panel_thickness_mm"], 3.20, places=6
        )
        self.assertEqual(
            feature["formant_part_alignment"][0]["part"], "panel"
        )
        self.assertEqual(feature["formant_part_alignment"][2]["part"], "back")

    def test_rerun_is_field_identical(self) -> None:
        rerun = run_analysis(DATA_DIR)
        first_guitars = {
            guitar["guitar_id"]: guitar for guitar in self.analysis["guitars"]
        }
        second_guitars = {
            guitar["guitar_id"]: guitar for guitar in rerun["guitars"]
        }
        for guitar_id in first_guitars:
            self.assertEqual(
                json.dumps(first_guitars[guitar_id], sort_keys=True),
                json.dumps(second_guitars[guitar_id], sort_keys=True),
            )


if __name__ == "__main__":
    unittest.main()
