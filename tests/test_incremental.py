import unittest

from labflow.generator import generate_scenario
from labflow.incremental import run_incremental
from labflow.model import Policy
from labflow.validation import validate_and_build


class IncrementalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario, errors = validate_and_build(generate_scenario())
        assert not errors, errors
        cls.policy = Policy(switch_window=2, retransmit_window=2)

    def test_takeover_tweak_matches_full_recompute(self):
        report = run_incremental(
            self.scenario, self.policy,
            [{"param": "takeover_rate", "gateway_id": "GWB1", "value": 30}])
        self.assertIsNone(report["first_difference"])
        self.assertTrue(report["identical"])
        self.assertTrue(report["full_recompute_result"]["conservation"]["all_balanced"])

    def test_global_window_tweak_matches_full_recompute(self):
        report = run_incremental(
            self.scenario, self.policy,
            [{"param": "retransmit_window", "value": 4}])
        self.assertTrue(report["identical"])

    def test_affected_scope_classification(self):
        from labflow.incremental import affected_scope
        scope = affected_scope(
            self.scenario, self.policy,
            {"param": "service_rate", "gateway_id": "GW02"})
        self.assertEqual(scope["gateways"], ["GW02"])
        self.assertIn("AGG-A", scope["aggnodes"])
        self.assertTrue(scope["instruments"])

    def test_node_entry_identity_arrival_equals_served_plus_rejected(self):
        result = run_incremental(
            self.scenario, self.policy,
            [{"param": "takeover_rate", "gateway_id": "GWB2", "value": 26}])
        for check in result["full_recompute_result"]["conservation"]["checks"]:
            if check["scope"] == "NODE_ENTRY":
                self.assertEqual(
                    check["arrival"],
                    check["served"] + check["rejected"] + check["occupancy_delta"])


if __name__ == "__main__":
    unittest.main()

