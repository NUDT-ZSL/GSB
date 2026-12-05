from __future__ import annotations

import unittest

import numpy as np

from am_chain.config import PipelineConfig
from am_chain.geometry import box_sdf, cylinder_sdf, default_primitives
from am_chain.pipeline import parse_layer_range
from am_chain.sample import build_sample


class SampleAndGeometryTests(unittest.TestCase):
    def test_fixed_seed_is_reproducible(self) -> None:
        first = build_sample(seed=1008, layer_height=0.5)
        second = build_sample(seed=1008, layer_height=0.5)
        np.testing.assert_array_equal(first["points"], second["points"])
        np.testing.assert_array_equal(first["reference_normals"], second["reference_normals"])
        self.assertEqual(first["manifest"]["sparse_layer_intervals"], [[1, 2]])

    def test_required_primitives_and_markers(self) -> None:
        sample = build_sample(seed=1008, layer_height=0.5)
        roles = {primitive["role"] for primitive in sample["primitives"]}
        self.assertIn("support", roles)
        self.assertIn("overhang", roles)
        self.assertIn("thin_wall", roles)
        marker_kinds = {marker["kind"] for marker in sample["manifest"]["dangling_markers"]}
        self.assertEqual(marker_kinds, {"layer_gap", "horizontal_offset", "unsupported_overhang"})

    def test_analytic_sdf_signs(self) -> None:
        cylinder = next(p for p in default_primitives() if p["id"] == "SUP-B")
        inside = cylinder_sdf(np.array([[0.0, 0.0, 2.0]]), cylinder["params"])[0]
        outside = cylinder_sdf(np.array([[2.0, 0.0, 2.0]]), cylinder["params"])[0]
        self.assertLess(inside, 0.0)
        self.assertGreater(outside, 0.0)
        wall = next(p for p in default_primitives() if p["id"] == "WALL-01")
        wall_inside = box_sdf(np.array([[4.25, 0.0, 2.5]]), wall["params"])[0]
        wall_outside = box_sdf(np.array([[5.0, 0.0, 2.5]]), wall["params"])[0]
        self.assertLess(wall_inside, 0.0)
        self.assertGreater(wall_outside, 0.0)

    def test_parse_layer_range(self) -> None:
        self.assertEqual(parse_layer_range("1,2,4:6"), {1, 2, 4, 5, 6})
        self.assertEqual(parse_layer_range(None), set())
        self.assertEqual(PipelineConfig().layer_height, 0.5)


if __name__ == "__main__":
    unittest.main()
