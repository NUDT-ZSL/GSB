import unittest

from flow_cpd.generator import SampleGenerator
from flow_cpd.ingestion import normalize, load_caliber


class IngestionTest(unittest.TestCase):
    def setUp(self):
        self.sample = SampleGenerator(20240607).generate()
        self.caliber = load_caliber(self.sample["caliber"])
        self.report = normalize(
            self.sample["observations"], self.caliber,
            self.sample["start_month"], self.sample["end_month"])

    def test_continuous_month_grid_and_imputation_flag(self):
        norm = self.report.series[("ST02", "inflow")]
        self.assertEqual(len(norm.months), 72)
        self.assertEqual(norm.months[0], 201901)
        self.assertEqual(norm.months[-1], 202412)
        self.assertIn(202005, norm.imputed_months)
        self.assertTrue(norm.imputed[norm.months.index(202005)])

    def test_imputation_is_finite_and_local(self):
        norm = self.report.series[("ST02", "inflow")]
        idx = norm.months.index(202005)
        self.assertAlmostEqual(
            norm.values[idx],
            (norm.values[idx - 1] + norm.values[idx + 1]) / 2, places=4)

    def test_duplicate_keeps_latest_load_order(self):
        self.assertTrue(self.report.duplicates)
        dup = next(d for d in self.report.duplicates
                   if (d["station"], d["direction"], d["month"])
                   == ("ST01", "outflow", 202108))
        self.assertEqual(dup["kept_load_order"], 2)
        self.assertIn("rule", dup)

    def test_caliber_attribution(self):
        norm = self.report.series[("ST01", "inflow")]
        self.assertEqual(norm.caliber_at_month[202105], "v1")
        self.assertEqual(norm.caliber_at_month[202106], "v2")
        self.assertEqual(norm.caliber_at_month[202309], "v3")

    def test_missing_stats_present(self):
        stats = {(s["station"], s["direction"]): s
                 for s in self.report.missing_stats}
        self.assertEqual(stats[("ST02", "inflow")]["missing_count"], 1)


if __name__ == "__main__":
    unittest.main()
