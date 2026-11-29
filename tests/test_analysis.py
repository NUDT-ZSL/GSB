from __future__ import annotations

import unittest

import numpy as np

from ceramic_workbench.analysis import dispersion_summary
from ceramic_workbench.attribution import AttributionConfig, attribute
from ceramic_workbench.color import delta_e_00_scalar
from ceramic_workbench.generator import generate_sample
from ceramic_workbench.workbench import WorkbenchSession


class AnalysisAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sample = generate_sample(42)
        cls.session = WorkbenchSession.from_generated(cls.sample)
        cls.analysis = cls.session.analysis

    def test_white_balance_reduces_dispersion(self) -> None:
        summary = dispersion_summary(self.analysis)
        self.assertTrue(summary["substantial_drop"])
        for row in summary["regions"]:
            if row["before"] > 1e-6:
                self.assertLess(row["after"], row["before"] * 0.5, row)
        self.assertGreater(float(np.ptp(self.analysis.gains["warm"])), 0.05)
        self.assertGreater(float(np.ptp(self.analysis.gains["cool"])), 0.05)

    def test_reflection_suppression_and_pale_region(self) -> None:
        glaze_area = int(np.count_nonzero(self.analysis.region_mask))
        self.assertLessEqual(int(self.analysis.residual_mask.sum()) / glaze_area, 0.010)
        self.assertTrue(all(r.l_std_after <= self.session.config.l_std_limit for r in self.analysis.region_results.values()))
        self.assertGreater(self.analysis.region_results[4].coverage, 0.08)
        self.assertLess(self.analysis.region_results[1].coverage, 0.08)
        self.assertLess(self.analysis.region_results[6].coverage, 0.08)
        self.assertLess(
            self.analysis.region_results[4].l_std_after,
            self.analysis.region_results[4].l_std_before,
        )

    def test_delta_e_ranking_matches_truth(self) -> None:
        measured = [result.region_id for result in self.analysis.sorted_over_limit()]
        truth_de = {
            rid: delta_e_00_scalar(
                self.sample.truth_actual_mean_lab[rid],
                np.asarray(self.sample.truth_region_labs[rid]),
            )
            for rid in self.analysis.region_results
        }
        truth = sorted(
            (rid for rid, value in truth_de.items() if value > self.analysis.threshold_delta_e),
            key=lambda rid: (-truth_de[rid], rid),
        )
        self.assertEqual(measured, truth)
        self.assertEqual(measured, [2, 5, 3])

    def test_attribution_matches_injection(self) -> None:
        self.assertEqual(self.analysis.region_results[2].cause_code, "recipe_color_shift")
        self.assertEqual(self.analysis.region_results[3].cause_code, "thickness_nonuniformity")
        self.assertEqual(self.analysis.region_results[5].cause_code, "recipe_color_shift")
        self.assertNotEqual(self.analysis.region_results[4].cause_code, "recipe_color_shift")
        self.assertIn(self.analysis.region_results[4].cause_code, {"reflection_suppressed", "reflection_artifact"})
        self.assertTrue(self.analysis.region_results[2].needs_rework)
        self.assertTrue(self.analysis.region_results[4].needs_reshoot)

    def test_high_reflection_is_not_blamed_on_recipe(self) -> None:
        result = attribute(
            region_id=99,
            delta_e=5.0,
            delta_lab=np.array([2.0, -2.0, 1.0]),
            coverage=0.12,
            residual_score=0.0,
            thickness_proxy=0.5,
            l_gradient=0.2,
            l_gradient_correlation=0.1,
            hue_angle_deg=160.0,
            confidence=0.7,
            config=AttributionConfig(),
        )
        self.assertEqual(result.cause_code, "reflection_artifact")
        self.assertFalse(result.needs_rework)
        self.assertTrue(result.needs_reshoot)


if __name__ == "__main__":
    unittest.main()

