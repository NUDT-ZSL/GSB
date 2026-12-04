from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from composite_lod.camera import Camera
from composite_lod.damage import compute_damage_coverage
from composite_lod.lod import build_all_lod_hierarchies
from composite_lod.morph import build_morph_mesh
from composite_lod.paths import load_json
from composite_lod.sample import generate_composite_sample


class KernelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_json("config/kernel_config.json")
        cls.sample = generate_composite_sample(cls.config)
        cls.lods = build_all_lod_hierarchies(cls.sample, cls.config)

    def test_fixed_seed_is_reproducible(self) -> None:
        other = generate_composite_sample(self.config)
        for left, right in zip(self.sample.layers, other.layers):
            np.testing.assert_array_equal(left.vertices, right.vertices)
            np.testing.assert_array_equal(left.triangles, right.triangles)
            np.testing.assert_allclose(left.normals, right.normals, atol=1e-12)

    def test_lod_counts_and_error_bounds(self) -> None:
        for layer, hierarchy in zip(self.sample.layers, self.lods):
            previous_triangles = layer.triangles.shape[0]
            for level in hierarchy.levels:
                self.assertLessEqual(level.error_upper_bound, level.configured_error_bound + 1e-9)
                self.assertEqual(level.vertex_count, level.coarse_grid_size**2)
                self.assertEqual(level.triangle_count, 2 * (level.coarse_grid_size - 1) ** 2)
                self.assertLessEqual(level.triangle_count, previous_triangles)
                previous_triangles = level.triangle_count

    def test_camera_projection_scale(self) -> None:
        camera = Camera(
            frame_index=0,
            name="test",
            position=np.array([0.0, 0.0, 5.0]),
            target=np.array([0.0, 0.0, 0.0]),
            fov_y_deg=90.0,
            width=100,
            height=100,
        )
        screen, depth = camera.project_points(np.array([[1.0, 0.0, 0.0]]))
        self.assertAlmostEqual(depth[0], 5.0, places=10)
        self.assertAlmostEqual(camera.focal_px, 50.0, places=10)
        self.assertAlmostEqual(screen[0, 0], 60.0, places=8)
        self.assertAlmostEqual(screen[0, 1], 50.0, places=8)

    def test_damage_coverage_boundary(self) -> None:
        marker = self.sample.markers[0]
        coverage = compute_damage_coverage(
            self.sample.layer(marker.layer_id), marker, self.config["damage"]
        )
        self.assertGreater(coverage.covered_triangle_count, 0)
        self.assertGreater(len(coverage.boundary_edges), 0)
        edge_set = {tuple(sorted(edge)) for edge in coverage.boundary_edges}
        for edge in coverage.boundary_edges:
            self.assertIn(tuple(sorted(edge)), edge_set)

    def test_morph_vertices_stay_on_lines(self) -> None:
        layer = self.sample.layers[4]
        hierarchy = self.lods[4]
        morph = build_morph_mesh(layer, hierarchy, 2, 4, 0.37)
        reconstructed = (
            (1.0 - morph.weight) * morph.endpoint_from_positions
            + morph.weight * morph.endpoint_to_positions
        )
        np.testing.assert_allclose(morph.vertices, reconstructed, atol=1e-12)
        self.assertLessEqual(morph.max_line_error, self.config["morph"]["line_tolerance"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
