from __future__ import annotations

import dataclasses
import unittest
from pathlib import Path

from transparent_hull.io import load_scene
from transparent_hull.peeling import peel_scene, prefix_fragment_table
from transparent_hull.pits import evaluate_pit_visibility


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def _ordered(table) -> bool:
    return all(
        all(pixel[i].depth <= pixel[i + 1].depth for i in range(len(pixel) - 1))
        for pixel in table.pixels
    )


class SortingVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.four = load_scene(DATA / "scene_four_layers")
        cls.two = load_scene(DATA / "scene_two_layers")
        cls.occluded = load_scene(DATA / "scene_occluded_pit")

    def test_two_layer_fragments_are_depth_sorted_and_traceable(self):
        result = peel_scene(self.two)
        self.assertTrue(_ordered(result.table))
        stats = result.table.stats()
        self.assertEqual(stats["duplicate_sort_key_pixel_count"], 0)
        self.assertEqual(set(stats["per_layer"]), {"0", "1"})
        for pixel in result.table.pixels:
            for frag in pixel:
                if frag.kind == "coating":
                    self.assertTrue(frag.interface_id.startswith("IF-L"))
                    self.assertGreaterEqual(frag.triangle_index, 0)
                    self.assertIn("scene.npz", frag.source)
        vis = evaluate_pit_visibility(self.two, result.table)
        self.assertFalse(vis.pit_summary["PIT-RIGHT-01"]["fully_occluded"])
        self.assertEqual(
            vis.pit_summary["PIT-RIGHT-01"]["deepest_visible_layer_id"], 1
        )

    def test_four_layer_full_stack_occludes_right_pit(self):
        result = peel_scene(self.four)
        self.assertTrue(_ordered(result.table))
        vis = evaluate_pit_visibility(self.four, result.table)
        right = vis.pit_summary["PIT-RIGHT-01"]
        self.assertTrue(right["fully_occluded"])
        self.assertEqual(right["deepest_visible_layer_id"], 2)
        self.assertEqual(right["per_layer"]["3"]["visible_pixel_count"], 0)
        left = vis.pit_summary["PIT-LEFT-02"]
        self.assertFalse(left["fully_occluded"])

    def test_two_layer_prefix_keeps_pit_visible(self):
        result = peel_scene(self.four)
        prefix = prefix_fragment_table(result.table, (0, 1))
        vis = evaluate_pit_visibility(self.four, prefix)
        for pit_id in ("PIT-RIGHT-01", "PIT-LEFT-02"):
            self.assertFalse(vis.pit_summary[pit_id]["fully_occluded"])
            self.assertEqual(
                vis.pit_summary[pit_id]["deepest_visible_layer_id"], 1
            )

    def test_dedicated_occluded_sample_is_fully_occluded(self):
        result = peel_scene(self.occluded)
        vis = evaluate_pit_visibility(self.occluded, result.table)
        info = vis.pit_summary["PIT-OCCLUDED-01"]
        self.assertTrue(info["fully_occluded"])
        self.assertEqual(info["full_visible_pixel_count"], 0)
        self.assertEqual(len(vis.regions), 1)


if __name__ == "__main__":
    unittest.main()
