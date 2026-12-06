from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from transparent_hull.pipeline import run_pipeline


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "scene_four_layers"


class PipelineTests(unittest.TestCase):
    def test_full_pipeline_outputs_and_exact_local_full_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "result"
            result = run_pipeline(DATA, out)
            acceptance = result["acceptance"]
            self.assertTrue(acceptance["fragment_depth_order_ok"])
            self.assertEqual(acceptance["duplicate_sort_key_pixel_count"], 0)
            self.assertTrue(acceptance["local_full_exact"])
            self.assertTrue(acceptance["unaffected_pixels_exact"])
            self.assertTrue(acceptance["pit_layer_expectations_match"])
            self.assertIsNone(acceptance["first_mismatch"])
            self.assertIn("PIT-RIGHT-01", acceptance["fully_occluded_pits"])

            required = [
                out / "fragments/fragments.csv",
                out / "fragments/stats.json",
                out / "composite/composite.png",
                out / "composite/over_limit_pixels.csv",
                out / "pits/visibility.json",
                out / "pits/fully_occluded_regions.json",
                out / "color_audit/layer_shifts.json",
                out / "color_audit/over_tolerance_pixels.csv",
                out / "local_recompose/affected_pixels.csv",
                out / "local_recompose/affected_layers.json",
                out / "local_recompose/local_composite.png",
                out / "comparison/comparison.json",
                out / "diagnostics/diagnostic_view.png",
                out / "acceptance.json",
            ]
            for path in required:
                self.assertTrue(path.exists(), str(path))
            comparison = json.loads(
                (out / "comparison/comparison.json").read_text(encoding="utf-8")
            )
            self.assertTrue(comparison["consistent"])
            self.assertTrue(comparison["unaffected_pixels_exact"])
            local = np.load(out / "local_recompose/local_composite.npy")
            full = np.load(out / "comparison/full_after_modification.npy")
            self.assertTrue(np.array_equal(local, full))
            affected = json.loads(
                (out / "local_recompose/affected_layers.json").read_text(encoding="utf-8")
            )
            self.assertEqual(affected["repeeled_layers"], [1])
            self.assertIn(0, affected["dependency_layers"])
            self.assertIn(1, affected["dependency_layers"])

    def test_ior_only_modification_recomposes_only_modified_layer(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "result"
            result = run_pipeline(
                DATA, out, modify_layer=2, thickness_delta=0.0, ior=1.63
            )
            acceptance = result["acceptance"]
            self.assertTrue(acceptance["local_full_exact"])
            with (out / "local_recompose/affected_layers.json").open(
                "r", encoding="utf-8"
            ) as f:
                affected = json.load(f)
            self.assertEqual(affected["repeeled_layers"], [2])
            lower = json.loads((out / "color_audit/layer_shifts.json").read_text())
            self.assertIn("2", lower["layers"])


if __name__ == "__main__":
    unittest.main()
