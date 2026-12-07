from __future__ import annotations

import unittest

from gsb_correction.generator import build_sample
from gsb_correction.residency import ResidencyError, build_residency_plan, validate_pair


class ResidencyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.batch, self.models = build_sample()

    def test_all_pairs_are_enumerated_with_estimates_and_rejections(self) -> None:
        plan = build_residency_plan(self.models)
        self.assertEqual(len(plan["estimates"]), 9)
        selected = plan["selected_pair"]
        self.assertEqual(selected["draft_version"], "draft-v1")
        self.assertEqual(selected["target_version"], "target-v1")
        self.assertEqual(selected["estimated_mb"], 816.0)
        self.assertEqual(selected["margin_mb"], 208.0)
        self.assertIn("draft-v2|target-v3", plan["rejected_pairs"])
        self.assertIn("draft-v3|target-v3", plan["rejected_pairs"])
        for item in plan["estimates"]:
            if item["rejected"]:
                self.assertIsNotNone(item["rejection_reason"])
                self.assertLess(item["margin_mb"], 0.0)

    def test_switch_pair_must_fit_budget(self) -> None:
        valid = validate_pair(self.models, "draft-v3", "target-v2")
        self.assertEqual(valid["estimated_mb"], 992.0)
        self.assertEqual(valid["margin_mb"], 32.0)
        with self.assertRaises(ResidencyError):
            validate_pair(self.models, "draft-v3", "target-v3")

    def test_no_viable_pair_is_error(self) -> None:
        models = dict(self.models)
        models["budget_mb"] = 700.0
        with self.assertRaises(ResidencyError):
            build_residency_plan(models)

