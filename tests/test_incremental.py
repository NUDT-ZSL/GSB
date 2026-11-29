from __future__ import annotations

import unittest

import numpy as np

from ceramic_workbench.generator import generate_sample
from ceramic_workbench.models import LIGHT_NAMES
from ceramic_workbench.workbench import WorkbenchSession, WorkbenchStore


class IncrementalRecomputeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sample = generate_sample(42)
        self.session = WorkbenchSession.from_generated(self.sample)

    def test_recipe_update_only_touches_region(self) -> None:
        unaffected = self.session.analysis.region_results[3]
        unaffected_pixels = self.session.analysis.unified_linear.copy()
        verification = self.session.update_recipe(2, [63.0, -10.0, 2.0], verify=True)
        self.assertIsNotNone(verification)
        self.assertTrue(verification.ok, verification.message)
        self.assertIs(self.session.analysis.region_results[3], unaffected)
        np.testing.assert_array_equal(unaffected_pixels, self.session.analysis.unified_linear)
        self.assertEqual(self.session.events[-1].regions, (2,))

    def test_region_patch_matches_full_recompute(self) -> None:
        region_mask = self.session.analysis.region_mask == 4
        patches = {}
        for name in LIGHT_NAMES:
            image = self.session.sample.images_srgb[name].astype(np.float64)
            image[region_mask] *= np.array([1.08, 0.93, 1.05])
            patches[name] = np.rint(np.clip(image, 0.0, 255.0)).astype(np.uint8)
        unaffected = self.session.analysis.region_results[1]
        verification = self.session.replace_region_images(4, patches, verify=True)
        self.assertIsNotNone(verification)
        self.assertTrue(verification.ok, verification.message)
        self.assertIs(self.session.analysis.region_results[1], unaffected)
        self.assertEqual(self.session.events[-1].regions, (4,))

    def test_first_mismatch_reports_pixel_and_region(self) -> None:
        candidate = np.argwhere(self.session.analysis.region_mask == 5)[0]
        y, x = int(candidate[0]), int(candidate[1])
        self.session.analysis.unified_linear[y, x, 0] += 0.25
        verification = self.session._verify_against_full()
        self.assertFalse(verification.ok)
        self.assertEqual(verification.first_mismatch, (x, y))
        self.assertEqual(verification.mismatch_region, 5)
        self.assertIn(f"x={x}", verification.message)
        self.assertIn(f"y={y}", verification.message)

    def test_whole_sample_replacement_recomputes_all_regions(self) -> None:
        replacement = generate_sample(43)
        verification = self.session.replace_sample_images(
            {name: replacement.images_srgb[name] for name in LIGHT_NAMES},
            verify=True,
        )
        self.assertIsNotNone(verification)
        self.assertTrue(verification.ok, verification.message)
        self.assertEqual(self.session.events[-1].regions, tuple(self.session.region_ids))

    def test_store_keeps_other_sample_session_unchanged(self) -> None:
        other = WorkbenchSession.from_generated(generate_sample(43, sample_id="other-sample"))
        store = WorkbenchStore()
        store.add(self.session)
        store.add(other)
        other_result = other.analysis.region_results[1]
        other_unified = other.analysis.unified_linear.copy()
        self.session.update_recipe(2, [61.0, -11.0, 1.0])
        replacement = generate_sample(44)
        self.session.replace_sample_images(
            {name: replacement.images_srgb[name] for name in LIGHT_NAMES}
        )
        self.assertIs(other.analysis.region_results[1], other_result)
        np.testing.assert_array_equal(other.analysis.unified_linear, other_unified)


if __name__ == "__main__":
    unittest.main()

