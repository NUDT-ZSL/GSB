from __future__ import annotations

import copy
import unittest

from donation_preflight.engine import simulate_selected_requests
from donation_preflight.generator import generate_sample
from donation_preflight.model import build_model


class ValidationTests(unittest.TestCase):
    def test_invalid_declarations_are_reported_without_aborting(self) -> None:
        sample = copy.deepcopy(generate_sample())
        sample["channels"][0]["clients"][0]["decodable_encodings"].append("zstd")
        sample["upstream_instances"][0]["interfaces"]["donation_submit"][
            "available_encodings"
        ] = []
        sample["events"][0]["failover_instance_id"] = "donation-missing"

        model = build_model(sample)
        codes = {item["code"] for item in model.errors}
        self.assertIn("CFG-001", codes)
        self.assertIn("CFG-002", codes)
        self.assertIn("CFG-003", codes)
        results = simulate_selected_requests(model)
        self.assertEqual(len(results), 36)
        self.assertTrue(all("request_id" in item for item in results))

    def test_invalid_backup_target_must_be_declared(self) -> None:
        sample = copy.deepcopy(generate_sample())
        sample["upstream_instances"][0]["backup_instance_ids"] = ["donation-b"]
        model = build_model(sample)
        errors = [item for item in model.errors if item["code"] == "CFG-003"]
        self.assertTrue(
            any(item["message"] == "瞬断转投目标不是已声明备用实例" for item in errors)
        )

    def test_strategy_patch_unknown_reference_is_non_fatal(self) -> None:
        sample = generate_sample()
        patch = {
            "channel_weights": {"missing-channel": {"gzip": 2}},
            "interface_encodings": {
                "missing-instance": {"project_query": ["gzip"]}
            },
        }
        model = build_model(sample, patch, strategy_name="bad-patch")
        codes = {item["code"] for item in model.errors}
        self.assertIn("CFG-013", codes)
        results = simulate_selected_requests(model)
        self.assertEqual(len(results), 36)


if __name__ == "__main__":
    unittest.main()
