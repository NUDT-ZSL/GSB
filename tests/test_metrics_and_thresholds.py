import unittest

from germplasm_review.metrics import evaluate_sets, per_label_metrics, safe_div
from germplasm_review.thresholds import frequency_buckets, select_thresholds, stratified_split_by_label_frequency


class MetricsTests(unittest.TestCase):
    def test_zero_division_convention(self):
        self.assertEqual(safe_div(0, 0), 0.0)
        metrics = per_label_metrics([set(), set()], [set(), set()], ["missing"])
        self.assertEqual(metrics[0]["precision"], 0.0)
        self.assertEqual(metrics[0]["recall"], 0.0)
        self.assertEqual(metrics[0]["f1"], 0.0)

    def test_metrics_match_hand_calculation(self):
        truths = [{"A", "B"}, {"A"}, set()]
        predictions = [{"A"}, {"A", "C"}, {"C"}]
        result = evaluate_sets(truths, predictions, ["A", "B", "C"])
        self.assertAlmostEqual(result["overall"]["micro_precision"], 2 / 4)
        self.assertAlmostEqual(result["overall"]["micro_recall"], 2 / 3)
        self.assertAlmostEqual(result["overall"]["micro_f1"], 4 / 7)
        self.assertEqual(len(result["per_label"]), 3)

    def test_frequency_buckets_and_deterministic_threshold_selection(self):
        labels = ["frequent", "rare"]
        truths = [{"frequent"}, {"frequent"}, {"frequent", "rare"}, {"frequent"}]
        probabilities = [
            {"frequent": 0.80, "rare": 0.10},
            {"frequent": 0.70, "rare": 0.20},
            {"frequent": 0.90, "rare": 0.80},
            {"frequent": 0.60, "rare": 0.15},
        ]
        buckets = frequency_buckets(labels, truths)
        self.assertIn("frequent", buckets["high_frequency_labels"])
        self.assertIn("rare", buckets["low_frequency_labels"])
        thresholds, info = select_thresholds(labels, probabilities, truths, seed=7)
        self.assertEqual(set(thresholds), {"frequent", "rare"})
        self.assertIn("selection_rule", info)
        self.assertEqual(
            select_thresholds(labels, probabilities, truths, seed=7)[0],
            thresholds,
        )

    def test_stratified_split_is_deterministic(self):
        applications = [
            {"id": f"A{i}", "labels": ["common"] + (["rare"] if i < 2 else [])}
            for i in range(10)
        ]
        first = stratified_split_by_label_frequency(applications, 0.3, 11)
        second = stratified_split_by_label_frequency(applications, 0.3, 11)
        self.assertEqual([app["id"] for app in first[0]], [app["id"] for app in second[0]])
        self.assertEqual([app["id"] for app in first[1]], [app["id"] for app in second[1]])
        self.assertGreater(len(first[1]), 0)


if __name__ == "__main__":
    unittest.main()
