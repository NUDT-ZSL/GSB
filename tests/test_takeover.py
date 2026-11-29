import unittest

from labflow.backup import REJECTED_BUFFER, REJECTED_RATE, assign_takeover
from labflow.generator import generate_scenario
from labflow.model import Policy
from labflow.validation import validate_and_build


class TakeoverTest(unittest.TestCase):
    def setUp(self):
        self.scenario, errors = validate_and_build(generate_scenario())
        assert not errors, errors

    def test_rate_bound_rejection_when_limits_tight(self):
        policy = Policy(overrides={
            "GWB1": {"takeover_rate": 1},
            "GWB2": {"takeover_rate": 1},
        })
        assignment = assign_takeover(self.scenario, policy)
        statuses = [row["status"]
                    for event in assignment["events"] for row in event["instruments"]]
        self.assertIn(REJECTED_RATE, statuses)
        # 同一仪器在所有事件中最多出现一个目标网关。
        targets = {}
        for event in assignment["events"]:
            for row in event["instruments"]:
                if row["target_gateway_id"]:
                    targets.setdefault(row["instrument_id"], set()).add(
                        row["target_gateway_id"])
        for iid, gateway_set in targets.items():
            self.assertEqual(len(gateway_set), 1, iid)

    def test_buffer_overflow_in_default_scenario(self):
        from labflow.engine import simulate
        from labflow.backup import build_takeover_report

        policy = Policy()
        assignment = assign_takeover(self.scenario, policy)
        sim_result = simulate(self.scenario, policy, assignment)
        report = build_takeover_report(self.scenario, policy, assignment, sim_result)
        statuses = {row["status"] for row in report["instruments"]}
        self.assertIn(REJECTED_BUFFER, statuses)
        for gateway in report["gateway_reports"]:
            self.assertTrue(gateway["within_rate_bound"])


if __name__ == "__main__":
    unittest.main()

