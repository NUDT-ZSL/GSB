from __future__ import annotations

import unittest

import numpy as np

from ceramic_workbench.color import (
    delta_e_00,
    lab_to_linear_rgb,
    linear_rgb_to_lab,
    linear_rgb_to_srgb,
    srgb_to_linear_rgb,
)


class ColorTests(unittest.TestCase):
    def test_srgb_roundtrip(self) -> None:
        rgb = np.array(
            [
                [0.0, 0.0, 0.0],
                [0.2, 0.5, 0.9],
                [1.0, 1.0, 1.0],
            ]
        )
        linear = srgb_to_linear_rgb(rgb)
        restored = linear_rgb_to_srgb(linear)
        np.testing.assert_allclose(restored, rgb, atol=1e-12)

    def test_lab_roundtrip(self) -> None:
        linear = np.array([[0.02, 0.08, 0.18], [0.55, 0.42, 0.28]])
        lab = linear_rgb_to_lab(linear)
        restored = lab_to_linear_rgb(lab)
        np.testing.assert_allclose(restored, linear, atol=2e-6)

    def test_ciede2000_reference_pairs(self) -> None:
        pairs = [
            ((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
            ((50.0, 3.1571, -77.2803), (50.0, 0.0, -82.7485), 2.8615),
            ((50.0, 2.8361, -74.0200), (50.0, 0.0, -82.7485), 3.4412),
            ((50.0, -1.3802, -84.2814), (50.0, 0.0, -82.7485), 1.0000),
        ]
        for lab1, lab2, expected in pairs:
            value = float(delta_e_00(np.asarray(lab1), np.asarray(lab2)))
            self.assertAlmostEqual(value, expected, places=4)


if __name__ == "__main__":
    unittest.main()

