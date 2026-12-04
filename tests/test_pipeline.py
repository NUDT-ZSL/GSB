"""Regression tests for the deterministic bridge monitoring pipeline."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bridge_hm.config import DEFAULT_SEED, resolve_params
from bridge_hm.generator import generate_dataset
from bridge_hm.pipeline import analyze_dataset
from bridge_hm.reporting import write_all_outputs
from bridge_hm.revision import run_bias_revision
from bridge_hm.verification import verify_results


class PipelineTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.params = resolve_params(DEFAULT_SEED)
        cls.dataset = generate_dataset(seed=DEFAULT_SEED, params=cls.params)
        cls.analysis = analyze_dataset(cls.dataset)
        revision_config = cls.params["revision"]
        cls.revision = run_bias_revision(
            cls.dataset,
            cls.analysis,
            revision_config["device_id"],
            int(revision_config["bias_ms"]),
            revision_config.get("label"),
        )
        cls.verification = verify_results(cls.dataset, cls.analysis, cls.revision)

    def test_deterministic_generation_bytes(self) -> None:
        second = generate_dataset(seed=DEFAULT_SEED, params=self.params)
        self.assertEqual(self.dataset["files"], second["files"])
        self.assertIn("sensor_events.jsonl", self.dataset["files"])
        self.assertIn("ground_truth.json", self.dataset["files"])

    def test_parse_duplicates_and_regressions(self) -> None:
        anomalies = self.analysis["anomalies"]
        duplicate_anomalies = [
            item for item in anomalies if item["anomaly_type"] == "duplicate_timestamp"
        ]
        regression_anomalies = [
            item for item in anomalies if item["anomaly_type"] == "timestamp_regression"
        ]
        self.assertEqual(len(duplicate_anomalies), 12)
        self.assertGreaterEqual(len(regression_anomalies), 6)
        regression_event_ids = {item["event_id"] for item in regression_anomalies}
        for event in self.analysis["mapped_events"]:
            if event["event_id"] in regression_event_ids:
                self.assertEqual(event["sequence_status"], "pending_correction")
            if event["duplicate_timestamp"]:
                self.assertGreaterEqual(event["duplicate_group_size"], 2)
                self.assertGreaterEqual(event["arrival_seq"], 1)

    def test_bias_estimates_cover_truth(self) -> None:
        truth = self.dataset["ground_truth"]["clock_truth"]
        estimates = {item["device_id"]: item for item in self.analysis["estimates"]}
        for device_id, clock_truth in truth.items():
            estimate = estimates[device_id]
            self.assertLessEqual(
                estimate["interval_low_ms"], clock_truth["bias_ms"]
            )
            self.assertGreaterEqual(
                estimate["interval_high_ms"], clock_truth["bias_ms"]
            )
            self.assertEqual(
                estimate["confidence"], clock_truth["expected_confidence"]
            )
        low = estimates["DISP-D02"]
        self.assertEqual(low["confidence"], "low")
        self.assertGreaterEqual(low["uncertainty_half_width_ms"], 200)

    def test_window_counts_match_embedded_truth(self) -> None:
        truth_windows = {
            item["window_id"]: item
            for item in self.dataset["ground_truth"]["window_truth"]
        }
        for coverage in self.analysis["coverage"]:
            truth_window = truth_windows[coverage["window_id"]]
            self.assertEqual(
                coverage["covered_event_count"], truth_window["strict_event_count"]
            )
            self.assertEqual(coverage["type_counts"], truth_window["type_counts"])
            self.assertEqual(coverage["device_counts"], truth_window["device_counts"])
            self.assertEqual(
                set(coverage["covered_event_ids"]), set(truth_window["event_ids"])
            )

    def test_decision_ruling_branches(self) -> None:
        verdicts = {item["decision_id"]: item for item in self.analysis["verdicts"]}
        expected = self.dataset["ground_truth"]["expected_baseline_verdicts"]
        for ruling, decision_ids in expected.items():
            for decision_id in decision_ids:
                self.assertEqual(verdicts[decision_id]["ruling"], ruling)
        self.assertEqual(self.analysis["summary"]["ruling_counts"], {
            "insufficient_evidence": 4,
            "retain": 9,
            "rollback": 2,
        })
        self.assertEqual(verdicts["DEC-011"]["ruling"], "rollback")
        self.assertEqual(verdicts["DEC-011"]["trigger_event_count"], 0)
        self.assertEqual(verdicts["DEC-009"]["ruling"], "insufficient_evidence")
        self.assertEqual(verdicts["DEC-010"]["ruling"], "insufficient_evidence")

    def test_uncovered_categories_and_fixtures(self) -> None:
        counts = self.analysis["summary"]["uncovered_reason_counts"]
        self.assertGreater(counts.get("no_window", 0), 0)
        self.assertGreater(counts.get("boundary_cross_window", 0), 0)
        self.assertGreater(counts.get("low_confidence_cross_window", 0), 0)
        uncovered = {item["event_id"]: item for item in self.analysis["uncovered"]}
        sentinel = next(
            event
            for event in self.dataset["ground_truth"]["event_truth"]
            if "revision_sentinel" in event["scenario_tags"]
        )
        low_fixture = next(
            event
            for event in self.dataset["ground_truth"]["event_truth"]
            if "low_confidence_cross_boundary" in event["scenario_tags"]
        )
        self.assertEqual(uncovered[sentinel["event_id"]]["reason_code"], "boundary_cross_window")
        self.assertEqual(
            uncovered[low_fixture["event_id"]]["reason_code"],
            "low_confidence_cross_window",
        )

    def test_revision_local_full_and_unique_w03(self) -> None:
        comparison = self.revision["baseline_vs_revised"]
        self.assertTrue(self.revision["local_vs_full"]["consistent"])
        self.assertEqual(
            self.revision["local_vs_full"]["coverage_divergences"], []
        )
        self.assertEqual(
            self.revision["local_vs_full"]["decision_divergences"], []
        )
        self.assertEqual(comparison["divergent_window_ids"], ["W03"])
        self.assertEqual(comparison["first_divergent_window"], "W03")
        self.assertEqual(comparison["first_covered_count_baseline"], 0)
        self.assertEqual(comparison["first_covered_count_revised"], 1)
        self.assertEqual(comparison["first_covered_count_delta"], 1)
        changed = {
            item["decision_id"]
            for item in self.revision["affected_decisions"]
            if item["ruling_changed_by_revision"]
        }
        self.assertEqual(changed, {"DEC-007", "DEC-008"})

    def test_verification_report_passes(self) -> None:
        self.assertTrue(self.verification["passed"])
        self.assertEqual(self.verification["check_count"], 6)
        self.assertTrue(all(check["passed"] for check in self.verification["checks"]))

    def test_output_files_are_written(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bridge-hm-test-output-") as directory:
            written = write_all_outputs(
                self.dataset, self.analysis, directory, self.revision
            )
            for path in written.values():
                self.assertTrue(Path(path).is_file())
            diagnostic = json.loads(
                (Path(directory) / "diagnostic_views.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(diagnostic["window_views"]), 10)
            self.assertEqual(len(diagnostic["decision_views"]), 15)

    def test_cli_verify_entrypoint(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bridge-hm-cli-") as directory:
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "main.py"),
                    "verify",
                    "--seed",
                    str(DEFAULT_SEED),
                    "--output-dir",
                    directory,
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            report = json.loads(
                (Path(directory) / "verification_report.json").read_text(encoding="utf-8")
            )
            self.assertTrue(report["passed"])


if __name__ == "__main__":
    unittest.main()
