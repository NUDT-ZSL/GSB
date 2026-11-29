import unittest

from labflow.attribution import BACKPRESSURE, CAPACITY_LIMIT, DECLINE, SURGE
from labflow.backup import ASSIGNED
from labflow.generator import generate_scenario
from labflow.model import LossReason, Policy, RetransmitCode
from labflow.pipeline import run_pipeline
from labflow.validation import validate_and_build


def _run():
    scenario, errors = validate_and_build(generate_scenario())
    assert not errors, errors
    policy = Policy(switch_window=2, retransmit_window=2)
    return scenario, run_pipeline(scenario, policy)


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario, cls.result = _run()

    def test_conservation_balanced(self):
        report = self.result["conservation"]
        self.assertTrue(report["all_balanced"],
                        [c for c in report["checks"] if not c["balanced"]][:5])

    def test_queues_fully_drained(self):
        for node_id, accounts in self.result["simulation"]["node_accounts"].items():
            self.assertEqual(accounts[-1]["occupancy"], 0, node_id)

    def test_first_backlog_marked(self):
        first = self.result["simulation"]["first_backlog"]
        self.assertTrue(first)
        slots = [row["slot"] for row in first]
        self.assertEqual(slots, sorted(slots))

    def test_attribution_covers_three_cause_families(self):
        labels = {row["label"] for row in self.result["attribution"]}
        self.assertIn(SURGE, labels)
        self.assertIn(DECLINE, labels)
        self.assertIn(BACKPRESSURE, labels)
        self.assertTrue(all(row["candidate_labels"] for row in self.result["attribution"]))
        # 冷启动/基线不足时隙不得被误判为健康分下降或突增。
        for row in self.result["attribution"]:
            if row["backlog_start_slot"] < 2:
                self.assertEqual(row["label"], CAPACITY_LIMIT)

    def test_switch_gap_intervals_reference_events(self):
        gaps = self.result["gap_report"]
        switch_gaps = [iv for iv in gaps["intervals"]
                       if iv["primary_reason"] == LossReason.SWITCH_GAP]
        self.assertTrue(switch_gaps)
        for row in switch_gaps:
            self.assertIsNotNone(row["event_id"])
            self.assertGreaterEqual(row["missing_messages"], 1)
            self.assertEqual(row["end_slot"] - row["start_slot"] + 1,
                             row["duration_slots"])

    def test_retransmission_has_feasible_and_infeasible(self):
        report = self.result["retransmit_report"]
        codes = {row["code"] for row in report["feasible"] + report["infeasible"]}
        self.assertIn(RetransmitCode.OK, codes)
        self.assertTrue(RetransmitCode.WINDOW_EXPIRED in codes
                        or RetransmitCode.NO_CAPACITY_MARGIN in codes, codes)

    def test_takeover_assignment_is_unique_per_instrument(self):
        counts = {}
        for event in self.result["assignment"]["events"]:
            for row in event["instruments"]:
                if row["status"] == ASSIGNED:
                    counts.setdefault(row["instrument_id"], set()).add(
                        row["target_gateway_id"])
        for iid, targets in counts.items():
            self.assertEqual(len(targets), 1, iid)

    def test_backup_rate_bound_never_exceeded(self):
        for report in self.result["takeover_report"]["gateway_reports"]:
            self.assertTrue(report["within_rate_bound"], report["gateway_id"])

    def test_action_plan_stable_sorting(self):
        plan = self.result["action_plan"]
        keys = [(-row["importance"], -row["gap_duration"], row["instrument_id"])
                for row in plan]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual([row["sequence_no"] for row in plan],
                         list(range(1, len(plan) + 1)))
        pairs = [(row["instrument_id"], row["action_type"]) for row in plan]
        self.assertEqual(len(pairs), len(set(pairs)))
        for row in plan:
            self.assertIn("trigger_condition", row)
            self.assertIn("target_gateway_id", row)
            self.assertGreaterEqual(row["expected_gap_closure"], 0)

    def test_node_occupancy_series_integer_and_complete(self):
        horizon = self.scenario.horizon
        for node_id, accounts in self.result["simulation"]["node_accounts"].items():
            main = [acc for acc in accounts if not acc["drain"]]
            self.assertEqual(len(main), horizon, node_id)
            for acc in main:
                self.assertIsInstance(acc["occupancy"], int)
                self.assertGreaterEqual(acc["occupancy"], 0)


if __name__ == "__main__":
    unittest.main()

