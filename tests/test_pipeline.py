from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from lighting_capacity.config import load_config
from lighting_capacity.decision import decide_capacity
from lighting_capacity.generator import generate_dataset
from lighting_capacity.pipeline import analyze
from lighting_capacity.risk import assess_risk
from lighting_capacity.utils import project_root


ROOT = project_root()


class PipelineAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tempdir.name)
        cls.config = load_config(ROOT / "config" / "default.json")
        cls.result = analyze(
            config=cls.config,
            config_path=ROOT / "config" / "default.json",
            data_dir=cls.base / "data",
            output_dir=cls.base / "output",
            regenerate=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_01_validation_ledger_and_gaps(self) -> None:
        validation = self.result["validation"]
        self.assertEqual(validation["summary"]["rejected_outliers"], 6)
        self.assertEqual(validation["summary"]["excluded_offline"], 2)
        self.assertEqual(validation["summary"]["duplicate_rows_removed"], 12)
        self.assertEqual(validation["summary"]["merged_events"], 12)
        self.assertEqual(validation["summary"]["gap_minutes"], 7)
        self.assertEqual(len(validation["gap_ranges"]), 2)
        self.assertGreaterEqual(validation["summary"]["late_arrivals"], 10)
        self.assertEqual(validation["source_minute_crosscheck"]["status"], "match")
        ledger_entries = [
            item
            for item in validation["terminal_ledger"]
            if item["rejected_outlier"] or item["duplicate_rows_removed"]
        ]
        self.assertTrue(ledger_entries)
        self.assertTrue(all("affected_minute_ranges" in item for item in ledger_entries))

    def test_02_curve_shape_continuity_and_residual_intervals(self) -> None:
        capacity = self.result["capacity"]
        curves = [
            curve
            for dimension in capacity["dimensions"]
            for curve in dimension["curves"]
        ]
        self.assertEqual(len(curves), 6)
        for curve in curves:
            self.assertAlmostEqual(
                curve["continuity"]["left_value"],
                curve["continuity"]["right_value"],
                places=4,
            )
            self.assertEqual(curve["continuity"]["absolute_gap"], 0.0)
            rmse_limit = 1.0 if curve["metric"] == "latency_ms" else 0.02
            self.assertLess(curve["fit_residuals"]["rmse"], rmse_limit)
            self.assertEqual(len(curve["fit_residuals"]["largest_intervals"]), 3)
            self.assertIn("minute_start", curve["fit_residuals"]["largest_intervals"][0])

    def test_03_truth_deviation_and_gap_confidence_branch(self) -> None:
        audit = self.result["audit"]
        self.assertLess(audit["summary"]["max_abs_saturation_deviation_pct"], 8.0)
        dimensions = {
            item["dimension"]: item for item in self.result["capacity"]["dimensions"]
        }
        self.assertEqual(dimensions["message_rate"]["confidence"]["label"], "low")
        self.assertTrue(dimensions["message_rate"]["confidence"]["gap_minutes_near_knee"])
        self.assertIn("low confidence", dimensions["message_rate"]["confidence"]["data_gap_impact"])
        self.assertNotEqual(dimensions["connections"]["confidence"]["label"], "low")
        self.assertNotEqual(dimensions["command_rate"]["confidence"]["label"], "low")

    def test_04_cross_saturation_decisions_and_low_confidence_withhold(self) -> None:
        decisions = {
            item["dimension"]: item for item in self.result["decisions"]["decisions"]
        }
        for dimension in decisions:
            self.assertTrue(decisions[dimension]["triggered"])
            self.assertLess(decisions[dimension]["basis"]["headroom_pct"], 0.0)
        self.assertEqual(
            decisions["connections"]["status"], "approved_scale_out"
        )
        self.assertEqual(decisions["command_rate"]["status"], "approved_scale_out")
        self.assertEqual(decisions["connections"]["suggested_replicas"], 7)
        self.assertEqual(decisions["command_rate"]["suggested_replicas"], 7)
        self.assertEqual(decisions["message_rate"]["status"], "hold_low_confidence")
        self.assertIsNone(decisions["message_rate"]["suggested_replicas"])
        self.assertIsNone(decisions["message_rate"]["candidate_plan"])
        self.assertEqual(
            self.result["decisions"]["low_confidence_withholds"][0]["dimension"],
            "message_rate",
        )

    def test_05_risk_and_audit_attribution(self) -> None:
        self.assertEqual(self.result["risk"]["overall_level"], "high")
        connection_risk = next(
            item
            for item in self.result["risk"]["assessments"]
            if item["dimension"] == "connections"
        )
        self.assertEqual(connection_risk["level"], "high")
        self.assertIn("headroom", {item["category"] for item in connection_risk["sources"]})
        message_risk = next(
            item
            for item in self.result["risk"]["assessments"]
            if item["dimension"] == "message_rate"
        )
        self.assertEqual(message_risk["level"], "pending_confirmation")
        self.assertIn("reliable_saturation_estimate", message_risk["missing_input_categories"])

        audit = self.result["audit"]
        self.assertEqual(audit["summary"]["trigger_matches"], 3)
        self.assertEqual(audit["summary"]["trigger_mismatches"], 0)
        for row in audit["dimensions"]:
            self.assertIn(row["attribution"]["primary_owner"], {"curve_fit", "threshold_rule", "within_tolerance"})
            self.assertIn("primary_curve_id", row["cited_in_decision"])

    def test_06_persistent_outputs_and_trace(self) -> None:
        output_dir = Path(self.result["output_dir"])
        required = [
            "validation_report.json",
            "capacity_curves.json",
            "saturation_points.json",
            "decisions.json",
            "risk_report.json",
            "audit_view.json",
            "decision_trace.json",
            "capacity_curves.csv",
            "decisions.csv",
            "terminal_ledger.csv",
            "summary.md",
            "run_manifest.json",
        ]
        for name in required:
            self.assertTrue((output_dir / name).exists(), name)
        manifest = json.loads((output_dir / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["run_id"], self.result["run_id"])
        self.assertEqual(len(manifest["record_ids"]["curve_ids"]), 6)
        self.assertTrue((output_dir / "summary.md").read_text(encoding="utf-8").startswith("#"))
        trace = json.loads((output_dir / "decision_trace.json").read_text(encoding="utf-8"))
        connection_trace = next(item for item in trace["traces"] if item["dimension"] == "connections")
        self.assertEqual(
            connection_trace["curve_evidence"]["primary_curve_id"],
            "curve-connections-latency-ms",
        )

    def test_07_deterministic_generator(self) -> None:
        first = generate_dataset(self.config, self.base / "det-a")
        second = generate_dataset(copy.deepcopy(self.config), self.base / "det-b")
        for file_name in ("report_stream.csv", "minute_series.csv", "ground_truth.json"):
            self.assertEqual(
                (self.base / "det-a" / file_name).read_bytes(),
                (self.base / "det-b" / file_name).read_bytes(),
            )
        terminal = "LT-0042"
        rows_a = [
            line
            for line in (self.base / "det-a" / "report_stream.csv").read_text(encoding="utf-8").splitlines()
            if line.startswith(terminal + ",")
        ]
        rows_b = [
            line
            for line in (self.base / "det-b" / "report_stream.csv").read_text(encoding="utf-8").splitlines()
            if line.startswith(terminal + ",")
        ]
        self.assertEqual(rows_a, rows_b)
        self.assertEqual(first["seed"], second["seed"])

    def test_08_closed_window_vetoes_expansion_plans(self) -> None:
        config = load_config(ROOT / "config" / "window-closed.json")
        result = analyze(
            config=config,
            config_path=ROOT / "config" / "window-closed.json",
            data_dir=self.base / "window-data",
            output_dir=self.base / "window-output",
            regenerate=True,
        )
        decisions = {item["dimension"]: item for item in result["decisions"]["decisions"]}
        self.assertEqual(decisions["connections"]["status"], "vetoed_change_window")
        self.assertEqual(decisions["command_rate"]["status"], "vetoed_change_window")
        self.assertIsNone(decisions["connections"]["suggested_replicas"])
        self.assertEqual(len(result["decisions"]["window_vetoes"]), 2)

    def test_09_threshold_veto_and_risk_levels(self) -> None:
        config = copy.deepcopy(self.config)
        capacity = {
            "dimensions": [
                {
                    "dimension": "connections",
                    "label_zh": "连接数",
                    "saturation_point": {"estimate": 100.0},
                    "confidence": {"label": "high", "gap_minutes_near_knee": []},
                }
            ]
        }
        series = [
            {
                "minute_start": config["window"]["current_time"],
                "is_gap": False,
                "connection_count": 70,
            }
        ]
        decision = decide_capacity(config=config, capacity_result=capacity, series=series)
        self.assertEqual(decision["decisions"][0]["status"], "no_expansion")
        self.assertEqual(decision["threshold_vetoes"][0]["veto_reason"], "headroom_threshold_not_crossed")

        base_decision = {
            "decision_id": "decision-test",
            "dimension": "connections",
            "triggered": True,
            "confidence": "high",
            "status": "approved_scale_out",
            "suggested_replicas": 7,
            "basis": {"current_load": 92.0, "headroom_pct": -8.0},
            "change_window": {"allowed": True, "remaining_minutes": 20},
        }

        low_config = copy.deepcopy(config)
        low_config["risk"].update(
            {
                "high_risk_headroom_pct": -15.0,
                "medium_risk_headroom_pct": -10.0,
                "high_risk_incident_count": 99,
                "medium_risk_incident_count": 99,
            }
        )
        low = assess_risk(
            config=low_config,
            decision_result={"decisions": [base_decision]},
            incidents=[],
        )
        self.assertEqual(low["overall_level"], "low")

        medium_config = copy.deepcopy(config)
        medium_config["risk"].update(
            {
                "high_risk_headroom_pct": -10.0,
                "medium_risk_headroom_pct": -5.0,
                "high_risk_incident_count": 99,
                "medium_risk_incident_count": 99,
            }
        )
        medium = assess_risk(
            config=medium_config,
            decision_result={"decisions": [base_decision]},
            incidents=[],
        )
        self.assertEqual(medium["overall_level"], "medium")

        high = assess_risk(
            config=config,
            decision_result={"decisions": [base_decision]},
            incidents=[
                {"time": config["window"]["current_time"], "severity": "critical"},
                {"time": config["window"]["current_time"], "severity": "critical"},
                {"time": config["window"]["current_time"], "severity": "warning"},
            ],
        )
        self.assertEqual(high["overall_level"], "high")

        pending_config = copy.deepcopy(config)
        pending_config["risk"]["minimum_evidence_available"] = False
        pending = assess_risk(
            config=pending_config,
            decision_result={"decisions": [base_decision]},
            incidents=[],
        )
        self.assertEqual(pending["overall_level"], "pending_confirmation")
        self.assertIn(
            "recent_incident_status_records",
            pending["missing_input_categories"],
        )


if __name__ == "__main__":
    unittest.main()

