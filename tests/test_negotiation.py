from __future__ import annotations

import unittest

from donation_preflight.generator import (
    adjusted_strategy,
    baseline_strategy,
    generate_sample,
)
from donation_preflight.pipeline import run_pipeline


class NegotiationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = run_pipeline(
            generate_sample(), baseline_strategy(), adjusted_strategy()
        )
        cls.baseline = {
            item["request_id"]: item
            for item in cls.result["baseline_report"]["request_results"]
        }
        cls.adjusted = {
            item["request_id"]: item
            for item in cls.result["adjusted_full_report"]["request_results"]
        }

    def test_weight_tie_uses_encoding_lexicographic_order(self) -> None:
        request = self.baseline["req-0023"]
        stage = request["negotiation"]["stages"][0]
        self.assertEqual(stage["intersection"], ["br", "deflate", "identity"])
        self.assertEqual(stage["selected_encoding"], "br")
        self.assertEqual(
            stage["weight_comparison_trace"][0]["rule"],
            "encoding_lexicographic_asc",
        )
        self.assertTrue(
            any(
                item["reason"] == "tie_break_lexicographic"
                for item in stage["eliminated_candidates"]
            )
        )

    def test_identity_only_is_plaintext_fallback(self) -> None:
        request = self.baseline["req-0006"]
        self.assertEqual(request["negotiation"]["selected_encoding"], "identity")
        self.assertTrue(request["negotiation"]["plaintext_fallback"])
        self.assertEqual(request["outcome_category"], "plaintext_fallback")
        self.assertEqual(
            request["negotiation"]["stages"][0]["selection_reason"],
            "identity_only",
        )

    def test_empty_intersection_without_fallback_is_untransmittable(self) -> None:
        request = self.baseline["req-0031"]
        self.assertEqual(request["outcome_category"], "untransmittable")
        self.assertIsNone(request["negotiation"]["selected_encoding"])
        self.assertEqual(
            request["diagnosis"]["failure_origin"],
            "upstream_intersection_empty",
        )
        detail = request["negotiation"]["mismatch_detail"]
        self.assertEqual(detail["client_decodable_encodings"], ["identity"])
        self.assertEqual(detail["upstream_available_encodings"], ["gzip"])
        self.assertEqual(
            detail["mismatch_pairs"],
            [{"client_encoding": "identity", "upstream_encoding": "gzip"}],
        )

    def test_empty_intersection_with_fallback_becomes_plaintext(self) -> None:
        fallback_strategy = adjusted_strategy()
        fallback_strategy["interface_encodings"] = {}
        fallback_strategy["interface_fallback"] = {
            "donation-c": {"project_query": True}
        }
        result = run_pipeline(
            generate_sample(), baseline_strategy(), fallback_strategy
        )
        request = next(
            item
            for item in result["adjusted_full_report"]["request_results"]
            if item["request_id"] == "req-0031"
        )
        self.assertEqual(request["outcome_category"], "plaintext_fallback")
        self.assertEqual(request["negotiation"]["selected_encoding"], "identity")
        self.assertTrue(
            request["negotiation"]["stages"][0]["fallback_policy_used"]
        )


if __name__ == "__main__":
    unittest.main()
