import copy
import unittest

from labflow.generator import generate_scenario
from labflow.model import ValidationCode
from labflow.validation import validate_and_build


class ValidationTest(unittest.TestCase):
    def setUp(self):
        self.data = generate_scenario()

    def test_clean_scenario_has_no_errors(self):
        scenario, errors = validate_and_build(copy.deepcopy(self.data))
        self.assertIsNotNone(scenario)
        self.assertEqual(errors, [])

    def test_instrument_gateway_missing_does_not_stop_others(self):
        data = copy.deepcopy(self.data)
        data["instruments"][0]["gateway_id"] = "GW-UNKNOWN"
        scenario, errors = validate_and_build(data)
        self.assertIsNotNone(scenario)
        self.assertTrue(any(e["code"] == ValidationCode.INSTR_GATEWAY_MISSING
                            for e in errors))
        self.assertEqual(len(scenario.instruments), len(self.data["instruments"]) - 1)

    def test_period_buffer_rate_validation(self):
        data = copy.deepcopy(self.data)
        data["instruments"][1]["period"] = 0
        data["gateways"][0]["buffer_cap"] = -3
        data["gateways"][1]["service_rate"] = -1
        _scenario, errors = validate_and_build(data)
        codes = {e["code"] for e in errors}
        self.assertIn(ValidationCode.INSTR_PERIOD_INVALID, codes)
        self.assertIn(ValidationCode.NODE_BUFFER_INVALID, codes)
        self.assertIn(ValidationCode.NODE_RATE_INVALID, codes)

    def test_success_exceeds_offered_reported_with_slot(self):
        data = copy.deepcopy(self.data)
        iid = data["instruments"][0]["instrument_id"]
        data["observed_success"][iid][5] = data["offered"][iid][5] + 10
        _scenario, errors = validate_and_build(data)
        self.assertTrue(any(e["code"] == ValidationCode.SERIES_SUCCESS_EXCEEDS
                            and e["slot"] == 5 for e in errors))

    def test_health_out_of_range(self):
        data = copy.deepcopy(self.data)
        data["health_gateway"]["GW01"][7] = 120
        _scenario, errors = validate_and_build(data)
        self.assertTrue(any(e["code"] == ValidationCode.HEALTH_OUT_OF_RANGE
                            and e["slot"] == 7 for e in errors))


if __name__ == "__main__":
    unittest.main()

