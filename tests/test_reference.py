from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from transparent_hull.colorref import (
    analytic_shell_reference,
    load_reference_csv,
    write_reference_csv,
)


class ReferenceTests(unittest.TestCase):
    def test_reference_is_monotone_and_channel_separated(self):
        ref = analytic_shell_reference()
        mid_ior = ref.ior.size // 2
        trans = ref.transmission_rgb[:, mid_ior, :]
        self.assertTrue(np.all(trans[0] >= trans[-1]))
        self.assertTrue(np.all(np.diff(trans[:, 0]) <= 1e-12))
        self.assertTrue(np.all(trans[1:, 2] > trans[1:, 1]))
        self.assertTrue(np.all(trans[1:, 1] > trans[1:, 0]))

    def test_csv_round_trip_preserves_interpolation(self):
        ref = analytic_shell_reference()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ref.csv"
            write_reference_csv(path, ref)
            loaded = load_reference_csv(path)
        t = 0.027
        ior = 1.53
        self.assertTrue(np.allclose(ref.shell_color(t, ior), loaded.shell_color(t, ior)))
        self.assertTrue(
            np.allclose(ref.transmission(t, ior), loaded.transmission(t, ior))
        )

    def test_tinted_color_uses_layer_base_rgb(self):
        ref = analytic_shell_reference()
        base = np.array([0.20, 0.50, 0.30])
        tint = ref.tinted_color(0.024, 1.46, base)
        self.assertTrue(np.all(tint >= 0.0) and np.all(tint <= 1.0))
        self.assertTrue(np.allclose(tint, base * ref.shell_color(0.024, 1.46)))


if __name__ == "__main__":
    unittest.main()
