"""End-to-end tests for the gallery SSR pipeline (unittest, no pytest)."""

from __future__ import annotations

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from gallery_ssr.hierarchy import HiZPyramid
from gallery_ssr.incremental import incremental_render, influence_mask
from gallery_ssr.render import Renderer, compute_occlusion_boundaries
from gallery_ssr.scene import generate_scene, mutate_scene
from gallery_ssr.truth import build_truth
from gallery_ssr.verify import (
    check_occlusion,
    check_truth_pixels,
    compare_results,
)


def small_scene(seed=7):
    return generate_scene(seed, width=48, height=32)


class TestSceneGeneration(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(small_scene(), small_scene())

    def test_mutation_changes_only_target(self):
        scene = small_scene()
        moved = mutate_scene(scene, {"kind": "frequency", "frequency_ghz": 7.5},
                             np.random.default_rng(0))
        self.assertEqual(scene["obstacles"], moved["obstacles"])
        self.assertNotEqual(scene["antenna"], moved["antenna"])


class TestPyramid(unittest.TestCase):
    def test_min_max_levels(self):
        depth = np.array(
            [
                [1.0, 2.0, 3.0, 4.0],
                [5.0, 6.0, 7.0, 8.0],
                [9.0, 10.0, 11.0, 12.0],
                [13.0, 14.0, 15.0, 16.0],
            ]
        )
        pyramid = HiZPyramid(depth)
        self.assertEqual(pyramid.level_count, 3)
        self.assertEqual(pyramid.min_levels[1][0, 0], 1.0)
        self.assertEqual(pyramid.max_levels[1][0, 0], 6.0)
        self.assertEqual(pyramid.min_levels[2][0, 0], 1.0)
        self.assertEqual(pyramid.max_levels[2][0, 0], 16.0)

    def test_odd_sizes(self):
        rng = np.random.default_rng(1)
        depth = rng.random((33, 47))
        pyramid = HiZPyramid(depth)
        self.assertEqual(pyramid.min_levels[-1].shape, (1, 1))
        self.assertAlmostEqual(pyramid.min_levels[-1][0, 0], float(depth.min()))
        self.assertAlmostEqual(pyramid.max_levels[-1][0, 0], float(depth.max()))


class TestRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene = small_scene()
        cls.renderer = Renderer(cls.scene)
        cls.outputs = cls.renderer.render()
        cls.truth = build_truth(cls.scene)

    def test_truth_pixels_within_tolerance(self):
        checks = check_truth_pixels(self.scene, self.truth, self.outputs)
        for check in checks:
            self.assertTrue(check["within_tolerance"], msg=str(check))

    def test_occlusion_visibility_matches_truth(self):
        mismatches = check_occlusion(self.truth, self.outputs["visibility"])
        self.assertEqual(mismatches, [])

    def test_occlusion_boundaries_on_depth_discontinuities(self):
        boundary = compute_occlusion_boundaries(self.renderer.gbuffer)
        depth = self.renderer.gbuffer["depth"]
        self.assertTrue(np.any(boundary))
        ys, xs = np.nonzero(boundary)
        for y, x in list(zip(ys, xs))[:50]:
            neighbors = depth[max(0, y - 1):y + 2, max(0, x - 1):x + 2]
            self.assertGreater(float(neighbors.max() - neighbors.min()), 0.0)

    def test_render_deterministic(self):
        again = Renderer(self.scene).render()
        report, _ = compare_results(self.outputs, again)
        self.assertEqual(report["diff_pixel_count"], 0)


class TestIncremental(unittest.TestCase):
    def test_obstacle_shift_incremental_matches_full(self):
        old_scene = small_scene()
        mutation = {"kind": "obstacle_shift", "index": 1,
                    "delta": [0.9, -0.6, 0.0]}
        new_scene = mutate_scene(old_scene, mutation, np.random.default_rng(0))
        old_outputs = Renderer(old_scene).render()
        mask = influence_mask(old_scene, new_scene, old_outputs)
        self.assertTrue(np.any(mask))
        self.assertLess(int(np.count_nonzero(mask)), mask.size)
        merged = incremental_render(new_scene, old_outputs, mask)
        full = Renderer(new_scene).render()
        report, diff_mask = compare_results(merged, full)
        self.assertEqual(report["diff_pixel_count"], 0)
        self.assertEqual(report["max_channel_deviation"], 0.0)

    def test_antenna_change_marks_full_mask(self):
        old_scene = small_scene()
        new_scene = mutate_scene(
            old_scene, {"kind": "frequency", "frequency_ghz": 8.8},
            np.random.default_rng(0),
        )
        old_outputs = Renderer(old_scene).render()
        mask = influence_mask(old_scene, new_scene, old_outputs)
        self.assertTrue(np.all(mask))

    def test_noop_edit_empty_mask(self):
        scene = small_scene()
        outputs = Renderer(scene).render()
        mask = influence_mask(scene, scene, outputs)
        self.assertFalse(np.any(mask))


if __name__ == "__main__":
    unittest.main()
