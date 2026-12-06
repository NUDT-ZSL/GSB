import unittest

from germplasm_review.config import load_catalog
from germplasm_review.hierarchy import HierarchyCorrector, load_hierarchy, validate_hierarchy


class HierarchyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = load_catalog("data/seed_catalog.json")
        cls.valid = load_hierarchy("data/hierarchy_constraints.json")
        cls.invalid = load_hierarchy("data/hierarchy_invalid.json")

    def test_valid_constraints(self):
        result = validate_hierarchy(self.catalog, self.valid)
        self.assertTrue(result.ok)
        self.assertIsNone(result.first_violation)

    def test_invalid_constraints_return_e_hier_and_structures(self):
        result = validate_hierarchy(self.catalog, self.invalid)
        self.assertFalse(result.ok)
        self.assertEqual(result.first_violation["type"], "unknown_parent")
        self.assertEqual(result.first_violation["rule_id"], "H990")
        types = {item["type"] for item in result.violations}
        self.assertIn("hierarchy_cycle", types)
        self.assertIn("asymmetric_exclusion", types)

    def test_correction_adds_parents_and_keeps_higher_probability_exclusion(self):
        corrector = HierarchyCorrector(self.catalog, self.valid)
        probabilities = {
            "大豆": 0.91,
            "豆科": 0.70,
            "玉米": 0.88,
            "禾本科": 0.76,
            "发芽率偏低": 0.62,
            "发芽正常": 0.83,
        }
        result = corrector.correct(["大豆", "玉米", "发芽率偏低", "发芽正常"], probabilities)
        self.assertIn("豆科", result.labels)
        self.assertIn("禾本科", result.labels)
        self.assertIn("发芽正常", result.labels)
        self.assertNotIn("发芽率偏低", result.labels)
        self.assertIn("missing_parent", {item["type"] for item in result.violations})
        self.assertIn("mutual_exclusion", {item["type"] for item in result.violations})
        added = {item["label"] for item in result.corrections if item["action"] == "add_parent"}
        self.assertEqual(added, {"豆科", "禾本科"})


if __name__ == "__main__":
    unittest.main()
