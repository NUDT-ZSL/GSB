import copy
import unittest

from germplasm_pool.admission import simulate
from germplasm_pool.comparison import compare_decisions
from germplasm_pool.generator import generate_scenario
from germplasm_pool.reference import run_reference


class ReferenceComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = generate_scenario(20261208)
        cls.main = simulate(cls.scenario)["decisions"]
        cls.reference = run_reference(cls.scenario)

    def test_reference_matches_main_flow(self):
        comparison = compare_decisions(self.main, self.reference)
        self.assertTrue(comparison["consistent"])
        self.assertEqual(comparison["mismatch_count"], 0)
        self.assertIsNone(comparison["first_mismatch"])

    def test_retention_mismatch_is_classified(self):
        reference = copy.deepcopy(self.reference)
        index = 2
        reference[index]["retention_total"] += 1
        comparison = compare_decisions(self.main, reference)
        self.assertFalse(comparison["consistent"])
        first = comparison["first_mismatch"]
        self.assertEqual(first["ordinal"], index + 1)
        self.assertEqual(first["source"], "retention_accounting")
        self.assertIn("retention_total", first["different_fields"])
        self.assertIn("main", first)
        self.assertIn("reference", first)

    def test_priority_order_mismatch_is_classified(self):
        reference = copy.deepcopy(self.reference)
        reference[0], reference[1] = reference[1], reference[0]
        comparison = compare_decisions(self.main, reference)
        self.assertFalse(comparison["consistent"])
        first = comparison["first_mismatch"]
        self.assertEqual(first["source"], "priority_ordering")
        self.assertNotEqual(
            first["request_seq"], first["reference_request_seq"]
        )

    def test_admission_arithmetic_mismatch_is_classified(self):
        reference = copy.deepcopy(self.reference)
        reference[2]["margin_before"] += 1
        comparison = compare_decisions(self.main, reference)
        first = comparison["first_mismatch"]
        self.assertEqual(first["source"], "admission_arithmetic")
        self.assertIn("margin_before", first["different_fields"])


if __name__ == "__main__":
    unittest.main()
