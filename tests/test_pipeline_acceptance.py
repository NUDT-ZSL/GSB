"""验收测试：以样本注入真值逐项核对容差判定、讲评区间与重跑一致性。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from rhythm_audit.persistence import (
    canonical_json,
    load_run,
    replay_compare,
    save_run,
)
from rhythm_audit.pipeline import analyze_recording

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = REPO_ROOT / "data" / "samples"
ANNOTATION = REPO_ROOT / "data" / "annotations" / "rhythm_drill_001.json"
CONFIG = REPO_ROOT / "data" / "config" / "tolerance.json"
TRUTH_DIR = REPO_ROOT / "data" / "ground_truth"

SCENARIOS = ("qualified", "rush_only", "long_pause_only", "comprehensive")


class AcceptanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.truth = {
            scenario: json.loads((TRUTH_DIR / f"{scenario}.json").read_text(encoding="utf-8"))
            for scenario in SCENARIOS
        }
        self.results = {
            scenario: analyze_recording(
                SAMPLE_DIR / f"{scenario}.wav",
                ANNOTATION,
                CONFIG,
                "stu_acceptance",
                "batch_acceptance",
                scenario,
                f"run_{scenario}",
            )
            for scenario in SCENARIOS
        }

    def test_reference_bands_match_ground_truth(self) -> None:
        for scenario, truth in self.truth.items():
            band = self.results[scenario]["reference_bands"][0]["band_id"]
            self.assertEqual(band, truth["expected_band"], scenario)

    def test_injected_codes_are_detected(self) -> None:
        for scenario, truth in self.truth.items():
            report = self.results[scenario]["sentence_reports"][0]
            observed = self._collect_codes(report)
            for expected_code in truth["expected_codes"]:
                self.assertIn(expected_code, observed, f"{scenario} 缺少 {expected_code}")

    def test_word_classes_match_ground_truth(self) -> None:
        for scenario, truth in self.truth.items():
            report = self.results[scenario]["sentence_reports"][0]
            classes = {
                word["classification"]
                for word in report["word_deviations"]
                if word["classification"] != "within_tolerance"
            }
            self.assertEqual(classes, set(truth["expected_word_classes"]), scenario)

    def test_qualified_sample_has_empty_deviation_conclusion(self) -> None:
        report = self.results["qualified"]["sentence_reports"][0]
        self.assertTrue(report["empty_deviation_conclusion"])
        self.assertEqual(report["reference_band"]["trace"]["syllable_ids"], [])
        self.assertEqual(self.results["qualified"]["deviation_register"]["syllables"], [])
        self.assertEqual(self.results["qualified"]["deviation_register"]["pauses"], [])
        self.assertEqual(self.results["qualified"]["deviation_register"]["words"], [])
        self.assertIn("空偏差结论", report["conclusion_text"])

    def test_every_syllable_keeps_boundary_evidence(self) -> None:
        for scenario in SCENARIOS:
            report = self.results[scenario]["sentence_reports"][0]
            for syllable in report["syllable_deviations"]:
                evidence = syllable["boundary_evidence"]
                self.assertLessEqual(evidence["valley_start_sample"], evidence["valley_end_sample"])
                self.assertEqual(syllable["status"] in {"early_out_of_tolerance", "late_out_of_tolerance"},
                                 abs(syllable["start_offset_ms"]) > syllable["tolerance_ms"])

    def test_rerun_is_field_by_field_identical(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            for scenario in SCENARIOS:
                first = analyze_recording(
                    SAMPLE_DIR / f"{scenario}.wav", ANNOTATION, CONFIG,
                    "stu", "batch", scenario, "run_a",
                )
                second = analyze_recording(
                    SAMPLE_DIR / f"{scenario}.wav", ANNOTATION, CONFIG,
                    "stu", "batch", scenario, "run_b",
                )
                save_run(store, first)
                save_run(store, second)
                loaded_first = load_run(store, "stu", "batch", "run_a")
                loaded_second = load_run(store, "stu", "batch", "run_b")
                comparison = replay_compare(loaded_first, loaded_second)
                self.assertTrue(comparison["identical"], comparison["differences"])

    def test_persisted_artifact_is_canonical_and_reloadable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            result = self.results["qualified"]
            path = save_run(store, result)
            raw = path.read_text(encoding="utf-8")
            self.assertEqual(raw, canonical_json(json.loads(raw)))
            reloaded = load_run(store, result["student_id"], result["batch_id"], result["run_id"])
            self.assertEqual(reloaded["input_fingerprints"], result["input_fingerprints"])

    @staticmethod
    def _collect_codes(report: dict) -> set[str]:
        codes = {syllable["status"] for syllable in report["syllable_deviations"]}
        for pause in report["pause_deviations"]:
            codes.add(pause["code"])
            for deviation in pause.get("deviation_types", []):
                codes.add(deviation)
        codes.update(word["classification"] for word in report["word_deviations"])
        codes.discard("within_tolerance")
        codes.discard("matched_pause")
        return codes


if __name__ == "__main__":
    unittest.main()

