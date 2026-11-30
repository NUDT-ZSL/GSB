from __future__ import annotations

import unittest

from wheel_review.evaluator import evaluate_annotations


class EvaluatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = evaluate_annotations(
            "samples/work_orders",
            "samples/annotations",
            "samples/rules/state_transitions.csv",
        )

    def test_baseline_metrics(self) -> None:
        baseline = self.result["baseline"]
        self.assertEqual(baseline["defect_precision"], 1.0)
        self.assertEqual(baseline["defect_recall"], 1.0)
        self.assertEqual(baseline["defect_f1"], 1.0)
        self.assertEqual(baseline["state_accuracy"], 1.0)
        self.assertEqual(baseline["transition_accuracy"], 1.0)

    def test_per_work_order_differences_are_empty_on_baseline(self) -> None:
        self.assertEqual(self.result["counts"]["false_positive"], 0)
        self.assertEqual(self.result["counts"]["false_negative"], 0)
        self.assertEqual(self.result["transition_differences"], [])
        for item in self.result["per_work_order"]:
            self.assertEqual(item["state_differences"]["expected_only"], [])
            self.assertEqual(item["state_differences"]["predicted_only"], [])


if __name__ == "__main__":
    unittest.main()
