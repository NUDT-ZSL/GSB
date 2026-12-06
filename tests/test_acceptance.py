"""Regression tests for deterministic generation and constructed branches."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from haptic_map.acceptance import run_acceptance
from haptic_map.engine import run_scenario
from haptic_map.generator import generate_scenario
from haptic_map.replay import compare_traces, simulate_scenario
from haptic_map.reporting import build_occupancy_curves


class AcceptanceTests(unittest.TestCase):
    def test_constructed_branches_replay_and_conservation(self) -> None:
        report = run_acceptance()
        self.assertTrue(report["all_passed"], msg=json.dumps(report["cases"], ensure_ascii=False, indent=2))
        self.assertTrue(report["core_branches_passed"])
        for case in report["cases"]:
            self.assertTrue(case["comparison"]["match"], msg=case["case"])
            self.assertTrue(case["conservation"]["ledger_invariant_holds"], msg=case["case"])

    def test_same_seed_produces_identical_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_path = Path(first) / "scenario"
            second_path = Path(second) / "scenario"
            generate_scenario(20261207, first_path)
            generate_scenario(20261207, second_path)
            for relative in ("model_declarations.json", "simulation_config.json", "requests.jsonl", "config_events.jsonl", "scenario_manifest.json"):
                left = (first_path / relative).read_bytes()
                right = (second_path / relative).read_bytes()
                self.assertEqual(left, right, msg=relative)

    def test_different_seed_can_change_ambient_records_but_keeps_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "seed"
            result = generate_scenario(42, path)
            self.assertGreaterEqual(result["valid_request_count_built"], 30)
            lines = (path / "requests.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertTrue(any("BAD-TILE-ZERO" in line for line in lines))
            config_text = (path / "config_events.jsonl").read_text(encoding="utf-8")
            self.assertIn("CFG-001", config_text)

    def test_default_seed_end_to_end_replay_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            scenario_dir = Path(tmp) / "scenario"
            generate_scenario(20261207, scenario_dir)
            result = run_scenario(scenario_dir)
            replay_trace = simulate_scenario(scenario_dir)
            comparison = compare_traces(result.trace, replay_trace)
            occupancy = build_occupancy_curves(result)
            self.assertTrue(comparison["match"], msg=json.dumps(comparison["first_difference"], ensure_ascii=False))
            self.assertTrue(occupancy["conservation"]["ledger_invariant_holds"])
            categories = {
                row["timeout"]["category"]
                for row in result.request_results
                if row.get("timeout")
            }
            self.assertIn("CAPACITY_INSUFFICIENT", categories)
            self.assertIn("THRESHOLD_TOO_STRICT", categories)
            self.assertIn("CONFIG_RECLAIMED", categories)
            self.assertTrue(any(row["final_state"] == "REJECTED_OVERSIZED" for row in result.request_results))


if __name__ == "__main__":
    unittest.main()

