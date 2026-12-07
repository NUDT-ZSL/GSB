"""Standard-library regression tests for the flood-gate kernel."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from floodgate.align import align_events, load_events
from floodgate.blindspots import summarize_blindspots
from floodgate.estimator import estimate_all
from floodgate.generator import SCENARIO_SPECS, generate_scenario
from floodgate.ledger import append_ledger, compute_run_id
from floodgate.runner import adjudicate_files, load_scaling
from floodgate.scaler import adjudicate
from floodgate.util import read_json_lines, sha256_file
from floodgate.verify import verify_sample


class GeneratedSceneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="floodgate-tests-")
        cls.root = Path(cls.temp.name)
        cls.scene_dirs: dict[str, Path] = {}
        cls.decision_dirs: dict[str, Path] = {}
        for scenario, spec in SCENARIO_SPECS.items():
            sample = cls.root / scenario
            generate_scenario(
                scenario,
                int(spec["default_seed"]),
                str(sample),
                pretty=False,
            )
            decision = sample / "decision"
            adjudicate_files(
                events_path=sample / "events.jsonl",
                scaling_path=sample / "scaling.json",
                ledger_path=sample / "ledger.jsonl",
                out_dir=decision,
            )
            cls.scene_dirs[scenario] = sample
            cls.decision_dirs[scenario] = decision

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_generation_is_byte_deterministic(self) -> None:
        sample = self.scene_dirs["steep_level_blackout"]
        with tempfile.TemporaryDirectory(prefix="floodgate-regen-test-") as temp:
            second = Path(temp) / "sample"
            generate_scenario(
                "steep_level_blackout", 1041, str(second), pretty=False
            )
            for filename in ("events.jsonl", "scaling.json", "truth.json"):
                self.assertEqual(
                    sha256_file(sample / filename),
                    sha256_file(second / filename),
                    filename,
                )

    def test_duplicate_resolution_uses_later_collector_clock(self) -> None:
        sample = self.scene_dirs["steep_level_blackout"]
        truth = json.loads((sample / "truth.json").read_text(encoding="utf-8"))
        scaling = load_scaling(sample / "scaling.json")
        events, alerts, _ = load_events(sample / "events.jsonl", scaling)
        aligned = align_events(events, alerts, scaling)
        duplicates = aligned["duplicates"]
        self.assertTrue(duplicates)
        for expected in truth["duplicates"]:
            actual = next(
                item
                for item in duplicates
                if item["station_id"] == expected["station_id"]
                and item["metric"] == expected["metric"]
                and item["logical_tick"] == expected["logical_tick"]
            )
            self.assertEqual(actual["winner_event_id"], expected["winner_event_id"])
            self.assertEqual(actual["winner_value"], expected["winner_value"])
            self.assertIn(
                expected["covered_event_id"], actual["covered_event_ids"]
            )
            self.assertGreater(
                actual["winner_collector_clock"], actual["covered_records"][0]["collector_clock"]
            )

    def test_missing_intervals_are_unobserved_not_zero(self) -> None:
        sample = self.scene_dirs["steep_level_blackout"]
        scaling = load_scaling(sample / "scaling.json")
        events, alerts, _ = load_events(sample / "events.jsonl", scaling)
        aligned = align_events(events, alerts, scaling)
        interval = next(
            item
            for item in aligned["missing_intervals"]
            if item["station_id"] == "S1" and item["metric"] == "water_level"
        )
        self.assertEqual((interval["start_tick"], interval["end_tick"]), (9, 23))
        self.assertEqual(interval["endpoint"], "S1-WL-01")
        self.assertEqual(interval["observed_state"], "unobserved")
        series = aligned["series"][("S1", "water_level")]
        for tick in range(9, 24):
            self.assertNotIn(tick, series["observed"])
        # There is no fabricated zero record anywhere in the aligned store.
        self.assertEqual(
            sum(record["value"] == 0.0 for record in series["observed"].values()),
            0,
        )

    def test_steep_level_gap_uses_same_station_relation_with_confidence(self) -> None:
        sample = self.scene_dirs["steep_level_blackout"]
        scaling = load_scaling(sample / "scaling.json")
        events, alerts, _ = load_events(sample / "events.jsonl", scaling)
        aligned = align_events(events, alerts, scaling)
        estimation = estimate_all(aligned, scaling)
        rows = [
            row
            for row in estimation["estimates"]
            if row["station_id"] == "S1" and row["metric"] == "water_level"
        ]
        self.assertEqual(len(rows), 15)
        self.assertTrue(
            all(row["source"] == "same_station_relation" for row in rows)
        )
        self.assertTrue(all(row["confidence"] >= 0.75 for row in rows))
        self.assertTrue(
            all(row["relation_id"] == "S1-LEVEL-FROM-FLOW-OPENING" for row in rows)
        )

    def test_flow_reverse_falls_back_to_low_confidence_neighbor(self) -> None:
        sample = self.scene_dirs["adjacent_flow_reverse"]
        scaling = load_scaling(sample / "scaling.json")
        events, alerts, _ = load_events(sample / "events.jsonl", scaling)
        aligned = align_events(events, alerts, scaling)
        estimation = estimate_all(aligned, scaling)
        rows = [
            row
            for row in estimation["estimates"]
            if row["station_id"] == "S2" and row["metric"] == "flow"
        ]
        self.assertEqual(len(rows), 10)
        self.assertTrue(
            all(row["source"] == "neighbor_propagation" for row in rows)
        )
        self.assertTrue(all(row["direction_conflict"] for row in rows))
        self.assertTrue(all(row["confidence"] <= 0.48 for row in rows))
        self.assertIn("S1", rows[0]["basis_station_ids"])
        self.assertIn("S3", rows[0]["basis_station_ids"])

    def test_cooling_gap_contains_unestimable_and_holds(self) -> None:
        decision_dir = self.decision_dirs["cooling_gap"]
        report = json.loads(
            (decision_dir / "decision_report.json").read_text(encoding="utf-8")
        )
        estimates = read_json_lines(decision_dir / "estimates.jsonl")
        unestimated = [
            row
            for row in estimates
            if row["source"] == "unestimated"
            and row["station_id"] == "S1"
            and row["metric"] == "water_level"
        ]
        self.assertEqual(
            sorted(row["logical_tick"] for row in unestimated), [17, 18]
        )
        holds = [
            decision
            for decision in report["decisions"]
            if decision["logical_tick"] in {17, 18}
            and decision["service_id"] == "telemetry-collector"
        ]
        self.assertTrue(all(decision["blind_spot_hold"] for decision in holds))
        self.assertTrue(
            all(
                decision["replicas_after"] == decision["replicas_before"]
                for decision in holds
            )
        )

    def test_control_floor_and_capacity_accounting(self) -> None:
        report = json.loads(
            (self.decision_dirs["adjacent_flow_reverse"] / "decision_report.json")
            .read_text(encoding="utf-8")
        )
        control = [
            decision
            for decision in report["decisions"]
            if decision["service_id"] == "gate-control-confirm"
        ]
        self.assertTrue(control)
        self.assertTrue(
            all(decision["replicas_after"] >= 3 for decision in control)
        )
        self.assertTrue(
            all(
                decision["capacity"]["shortfall_replicas"]
                == max(
                    0,
                    decision["capacity"]["required_replicas"]
                    - decision["replicas_after"],
                )
                for decision in control
            )
        )
        self.assertTrue(
            all(
                decision["capacity"]["satisfied"]
                == (decision["capacity"]["shortfall_replicas"] == 0)
                for decision in control
            )
        )
        self.assertTrue(
            any(decision["low_confidence_hold"] for decision in control)
        )

    def test_cooldown_and_step_suppression_are_audited(self) -> None:
        report = json.loads(
            (self.decision_dirs["steep_level_blackout"] / "decision_report.json")
            .read_text(encoding="utf-8")
        )
        collector = [
            decision
            for decision in report["decisions"]
            if decision["service_id"] == "telemetry-collector"
        ]
        self.assertTrue(any(item["cool_down"]["blocked"] for item in collector))
        self.assertTrue(any(item["step_control"]["limited"] for item in collector))
        for decision in collector:
            self.assertLessEqual(
                abs(decision["replicas_after"] - decision["replicas_before"]),
                decision["max_step"],
            )
            if decision["cool_down"]["blocked"]:
                self.assertEqual(
                    decision["replicas_after"], decision["replicas_before"]
                )

    def test_blind_spots_sorted_and_cross_cooling_flagged(self) -> None:
        blind = json.loads(
            (self.decision_dirs["cooling_gap"] / "blind_spots.json")
            .read_text(encoding="utf-8")
        )
        durations = [
            endpoint["cumulative_missing_ticks"] for endpoint in blind["endpoints"]
        ]
        self.assertEqual(durations, sorted(durations, reverse=True))
        s1 = next(
            endpoint
            for endpoint in blind["endpoints"]
            if endpoint["endpoint"] == "S1-WL-01"
        )
        self.assertIn("cooling_boundary_crossed", s1["priority_codes"])
        self.assertIn("unestimable_ticks", s1["priority_codes"])
        reverse_blind = json.loads(
            (
                self.decision_dirs["adjacent_flow_reverse"] / "blind_spots.json"
            ).read_text(encoding="utf-8")
        )
        s2_flow = next(
            endpoint
            for endpoint in reverse_blind["endpoints"]
            if endpoint["endpoint"] == "S2-FL-01"
        )
        self.assertIn(
            "cooling_boundary_and_low_neighbor_confidence",
            s2_flow["priority_codes"],
        )

    def test_truth_acceptance_passes_for_all_three_scenarios(self) -> None:
        for scenario in SCENARIO_SPECS:
            result = verify_sample(
                sample_dir=self.scene_dirs[scenario],
                decision_dir=self.decision_dirs[scenario],
            )
            self.assertTrue(result["passed"], result["failed_check_names"])
            self.assertEqual(result["scenario"], scenario)

    def test_ledger_is_idempotent(self) -> None:
        sample = self.scene_dirs["steep_level_blackout"]
        scaling = load_scaling(sample / "scaling.json")
        events, alerts, _ = load_events(sample / "events.jsonl", scaling)
        aligned = align_events(events, alerts, scaling)
        estimation = estimate_all(aligned, scaling)
        decision_result = adjudicate(aligned, estimation, scaling)
        events_hash = sha256_file(sample / "events.jsonl")
        scaling_hash = sha256_file(sample / "scaling.json")
        run_id = compute_run_id(events_hash, scaling_hash)
        with tempfile.TemporaryDirectory(prefix="floodgate-ledger-test-") as temp:
            ledger = Path(temp) / "ledger.jsonl"
            first = append_ledger(
                ledger,
                run_id=run_id,
                events_hash=events_hash,
                scaling_hash=scaling_hash,
                decisions=decision_result["decisions"],
            )
            second = append_ledger(
                ledger,
                run_id=run_id,
                events_hash=events_hash,
                scaling_hash=scaling_hash,
                decisions=decision_result["decisions"],
            )
            self.assertGreater(first["appended_entries"], 0)
            self.assertEqual(second["appended_entries"], 0)
            self.assertEqual(second["duplicate_service_tick_keys"], 0)
            self.assertEqual(
                second["total_entries_for_run"], len(decision_result["decisions"])
            )


if __name__ == "__main__":
    unittest.main()

