import unittest

import numpy as np

from flow_cpd.generator import SampleGenerator, MISSING_MONTHS, DUPLICATE_MONTHS


class GeneratorDeterminismTest(unittest.TestCase):
    def test_same_seed_byte_identical(self):
        first = SampleGenerator(20240607).generate()
        second = SampleGenerator(20240607).generate()
        self.assertEqual(first["observations"], second["observations"])
        self.assertEqual(first["caliber"], second["caliber"])
        self.assertEqual(first["truth_segments"], second["truth_segments"])

    def test_different_seed_differs(self):
        first = SampleGenerator(20240607).generate()
        other = SampleGenerator(20240608).generate()
        self.assertNotEqual(first["observations"], other["observations"])

    def test_embeds_known_regimes(self):
        sample = SampleGenerator(20240607).generate()
        modes = {row["mode"] for row in sample["truth_segments"]}
        self.assertIn("drift", modes)
        self.assertIn("variance", modes)
        self.assertTrue(sample["truth_bursts"])
        self.assertTrue(sample["holiday_months"])

    def test_contains_missing_and_duplicate_fixtures(self):
        sample = SampleGenerator(20240607).generate()
        keys = {(r["station"], r["direction"], r["month"])
                for r in sample["observations"]}
        for missing in MISSING_MONTHS:
            self.assertNotIn(missing, keys)
        for dup_key in DUPLICATE_MONTHS:
            rows = [r for r in sample["observations"]
                    if (r["station"], r["direction"], r["month"])
                    == dup_key]
            self.assertEqual(len(rows), 2)

    def test_values_are_finite(self):
        sample = SampleGenerator(20240607).generate()
        values = np.array([r["value"] for r in sample["observations"]])
        self.assertTrue(np.isfinite(values).all())


if __name__ == "__main__":
    unittest.main()
