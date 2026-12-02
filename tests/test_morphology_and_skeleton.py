from __future__ import annotations

import unittest

import numpy as np

from petro_connectivity.errors import PetroError
from petro_connectivity.masks import closing, label_components, opening
from petro_connectivity.skeleton import validate_skeleton, zhang_suen_thin


class MorphologyTests(unittest.TestCase):
    def test_opening_removes_scattered_noise_and_closing_keeps_gap(self) -> None:
        mask = np.zeros((17, 26), dtype=bool)
        mask[3:14, 2:7] = True
        mask[3:14, 16:21] = True
        mask[7, 3] = False  # single-pixel edge notch
        mask[1, 1] = True
        mask[1, 24] = True
        mask[15, 13] = True

        opened = opening(mask, 3)
        denoised = closing(opened, 3)
        self.assertFalse(opened[1, 1])
        self.assertFalse(opened[1, 24])
        self.assertFalse(opened[15, 13])
        self.assertTrue(denoised[7, 3])
        self.assertFalse(denoised[8, 11])
        _, components = label_components(denoised, connectivity=8)
        self.assertEqual(len(components), 2)


class SkeletonTests(unittest.TestCase):
    def test_thinning_is_one_pixel_and_preserves_components(self) -> None:
        mask = np.zeros((40, 60), dtype=bool)
        mask[8:32, 8:22] = True
        mask[9:31, 38:52] = True
        mask[29:33, 22:38] = True
        result = zhang_suen_thin(mask)
        validation = validate_skeleton(result.skeleton, mask)
        self.assertTrue(validation["contained"])
        self.assertTrue(validation["connectivity_preserved"])
        self.assertEqual(validation["two_by_two_block_count"], 0)
        self.assertEqual(validation["new_isolated_pixel_count"], 0)

    def test_outside_skeleton_pixel_raises_with_coordinates(self) -> None:
        mask = np.zeros((20, 20), dtype=bool)
        mask[4:14, 7:13] = True
        skeleton = np.zeros_like(mask)
        skeleton[3, 10] = True
        with self.assertRaises(PetroError) as context:
            validate_skeleton(skeleton, mask)
        error = context.exception
        self.assertEqual(error.code, "E_SKELETON")
        self.assertEqual(error.details["outside_coordinates_xy"][0], [10, 3])

    def test_two_by_two_does_not_disappear(self) -> None:
        mask = np.ones((2, 2), dtype=bool)
        result = zhang_suen_thin(mask)
        validation = validate_skeleton(result.skeleton, mask)
        self.assertTrue(validation["connectivity_preserved"])
        self.assertEqual(validation["skeleton_pixel_count"], 1)


if __name__ == "__main__":
    unittest.main()
