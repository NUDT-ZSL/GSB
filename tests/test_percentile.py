import unittest

from tunnel_adjudicator.percentile import nearest_rank_order, select_tail


class PercentileTest(unittest.TestCase):
    def test_nearest_rank_order_formula(self):
        self.assertEqual(nearest_rank_order(100, 90), 90)
        self.assertEqual(nearest_rank_order(77, 90), 70)  # ceil(69.3)
        self.assertEqual(nearest_rank_order(1, 90), 1)
        self.assertEqual(nearest_rank_order(10, 99), 10)

    def test_tail_set_and_neighbor_explanation(self):
        items = [
            {"request_id": f"r{i:02d}", "end_to_end_ms": value}
            for i, value in enumerate([10, 20, 30, 40, 50, 60, 70, 80, 90, 100])
        ]
        result = select_tail(items, 80)
        self.assertEqual(result["boundary_order"], 8)
        self.assertEqual(result["boundary_request_id"], "r07")
        self.assertEqual(result["boundary_value"], 80)
        self.assertEqual(result["tail_request_ids"], ["r07", "r08", "r09"])
        relations = {item["order"]: item["relation"] for item in result["neighbors"]}
        self.assertEqual(relations[7], "boundary_lower_neighbor")
        self.assertEqual(relations[8], "boundary")
        self.assertEqual(relations[9], "boundary_upper_neighbor")

    def test_tie_breaks_by_request_id_deterministically(self):
        items = [
            {"request_id": "b", "end_to_end_ms": 50},
            {"request_id": "a", "end_to_end_ms": 50},
            {"request_id": "c", "end_to_end_ms": 50},
        ]
        result = select_tail(items, 50)
        self.assertEqual(result["boundary_request_id"], "b")
        self.assertEqual(
            [entry["request_id"] for entry in result["ordered_series"]],
            ["a", "b", "c"],
        )


if __name__ == "__main__":
    unittest.main()
