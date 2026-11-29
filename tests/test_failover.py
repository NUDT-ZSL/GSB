from __future__ import annotations

import unittest

from donation_preflight.generator import (
    adjusted_strategy,
    baseline_strategy,
    generate_sample,
)
from donation_preflight.pipeline import run_pipeline


class FailoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = run_pipeline(
            generate_sample(), baseline_strategy(), adjusted_strategy()
        )
        cls.results = {
            item["request_id"]: item
            for item in cls.result["baseline_report"]["request_results"]
        }

    def test_failover_renegotiation_records_old_and_new_codec(self) -> None:
        request = self.results["req-0009"]
        record = request["failover"]
        self.assertIsNotNone(record)
        self.assertEqual(record["from_instance_id"], "donation-a")
        self.assertEqual(record["to_instance_id"], "donation-b")
        self.assertEqual(record["original_selected_encoding"], "br")
        self.assertEqual(record["new_selected_encoding"], "gzip")
        self.assertFalse(record["encodings_match"])
        self.assertTrue(record["renegotiation_transmittable"])

    def test_failover_to_empty_intersection_is_separately_attributed(self) -> None:
        request = self.results["req-0021"]
        self.assertEqual(request["outcome_category"], "failover_undecodable")
        self.assertEqual(
            request["diagnosis"]["failure_origin"],
            "failover_encoding_mismatch",
        )
        self.assertEqual(
            request["negotiation"]["failure_reason"],
            "failover_intersection_empty",
        )
        self.assertFalse(request["negotiation"]["transmittable"])

    def test_decoded_requests_verify_hash(self) -> None:
        for request in self.results.values():
            check = request["compression_check"]
            if check["attempted"]:
                self.assertTrue(check["decode_succeeded"])
                self.assertTrue(check["hash_matches"])
                self.assertEqual(
                    check["decoded_sha256"], check["payload_sha256"]
                )


if __name__ == "__main__":
    unittest.main()
