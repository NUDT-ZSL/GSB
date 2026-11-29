from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from chapter_studio.adjustments import (
    apply_adjustments,
    parse_adjustment_spec,
    validate_local_recompute,
)
from chapter_studio.analysis import run_analyses
from chapter_studio.compositor import (
    composite_premultiplied,
    composite_unpremultiplied_naive,
    reconstruct_from_ledger,
)
from chapter_studio.generator import generate_chapter
from chapter_studio.snapshot import verify_snapshot_checksums, write_snapshot
from chapter_studio.validation import validate_pipeline, verify_determinism


class ChapterStudioTests(unittest.TestCase):
    seed = 20261130
    chapter = 3
    width = 320
    height = 180

    @classmethod
    def setUpClass(cls) -> None:
        cls.project = generate_chapter(
            seed=cls.seed,
            chapter=cls.chapter,
            width=cls.width,
            height=cls.height,
        )
        cls.result = composite_premultiplied(cls.project, capture_ledger=True)
        cls.analyses = run_analyses(cls.project, cls.result)

    def test_generation_is_pixel_deterministic(self) -> None:
        repeated = generate_chapter(
            seed=self.seed,
            chapter=self.chapter,
            width=self.width,
            height=self.height,
        )
        self.assertEqual(
            [layer.layer_id for layer in self.project.layers],
            [layer.layer_id for layer in repeated.layers],
        )
        for original, duplicate in zip(self.project.layers, repeated.layers):
            np.testing.assert_array_equal(original.pixels, duplicate.pixels)
            self.assertEqual(original.blend_mode, duplicate.blend_mode)
            self.assertEqual(original.opacity, duplicate.opacity)
        np.testing.assert_array_equal(
            self.project.foreground_mask, repeated.foreground_mask
        )
        np.testing.assert_array_equal(
            self.project.foreground_outline, repeated.foreground_outline
        )
        self.assertEqual(
            [region.public_dict() for region in self.project.text_regions],
            [region.public_dict() for region in repeated.text_regions],
        )

    def test_premultiplied_ledger_reconstructs_every_pixel(self) -> None:
        self.assertIsNotNone(self.result.contributions)
        self.assertIsNotNone(self.result.weighted_source)
        reconstructed = reconstruct_from_ledger(self.result.contributions)
        self.assertLess(
            float(np.abs(reconstructed - self.result.premultiplied).max()),
            1.0e-6,
        )
        self.assertLess(
            float(
                np.abs(
                    self.result.contributions[:, :, :, 3].sum(axis=0)
                    - self.result.premultiplied[:, :, 3]
                ).max()
            ),
            1.0e-6,
        )
        modes = {layer.blend_mode for layer in self.project.layers}
        self.assertTrue({"normal", "multiply", "screen", "add"} <= modes)

    def test_truth_based_reports_are_nonempty(self) -> None:
        halo = self.analyses["halo"]["report"]
        spill = self.analyses["spill"]["report"]
        text = self.analyses["text"]["report"]
        order = self.analyses["order"]["report"]
        self.assertGreater(halo["violation_pixel_count"], 0)
        self.assertTrue(all(halo["by_level"][f"level_{i}"] > 0 for i in (1, 2, 3)))
        self.assertGreaterEqual(halo["band_count"], 1)
        self.assertGreater(spill["spill_pixel_count"], 0)
        self.assertGreaterEqual(spill["band_count"], 1)
        self.assertTrue(all(band["owner"]["layer_id"] for band in spill["bands"]))
        self.assertEqual(text["region_count"], 3)
        self.assertGreater(text["unreadable_region_count"], 0)
        for region in text["regions"]:
            if not region["readable"]:
                self.assertIn(
                    region["attribution"]["category"],
                    {
                        "background_too_bright",
                        "glow_overlay",
                        "layer_opacity_mismatch",
                    },
                )
        self.assertGreater(order["sensitive_pixel_count"], 0)
        self.assertGreater(order["region_count"], 0)
        for region in order["regions"]:
            self.assertIn(
                region["direction"],
                {
                    "screen_first_brighter",
                    "screen_first_darker",
                    "screen_first_more_chromatic",
                    "screen_first_less_chromatic",
                    "mixed",
                },
            )

    def test_straight_reference_differs_at_soft_edges(self) -> None:
        straight = composite_unpremultiplied_naive(self.project)
        rgb_delta = np.abs(
            straight.rgba[:, :, :3] - self.result.rgba[:, :, :3]
        ).max(axis=2)
        self.assertGreater(float(rgb_delta.max()), 1.0 / 255.0)
        self.assertLessEqual(
            float(
                np.abs(
                    straight.rgba[:, :, 3] - self.result.rgba[:, :, 3]
                ).max()
            ),
            1.0e-6,
        )

    def test_adjustment_closure_and_local_recompute(self) -> None:
        specs = [
            parse_adjustment_spec("interactive_object.blend_mode=screen"),
            parse_adjustment_spec("character.opacity=0.94"),
        ]
        change = apply_adjustments(self.project, specs)
        self.assertEqual(len(change.records), 2)
        self.assertTrue(change.affected_mask.any())
        self.assertIn("interactive_object", change.dependency_closure)
        self.assertIn("text_layout", change.dependency_closure)
        adjusted_result = composite_premultiplied(change.project)
        report, arrays = validate_local_recompute(
            self.project, change, adjusted_result
        )
        self.assertTrue(report["consistent"])
        self.assertIsNone(report["first_divergence"])
        self.assertEqual(
            report["affected_pixel_count"], int(change.affected_mask.sum())
        )
        self.assertLessEqual(float(arrays["diff"].max()), 1.0e-7)

    def test_full_validation_passes(self) -> None:
        deterministic = verify_determinism(self.project)
        validation = validate_pipeline(
            self.project,
            self.result,
            self.analyses,
            deterministic,
        )
        self.assertTrue(validation["passed"], validation)
        self.assertEqual(validation["failed_check_count"], 0)

    def test_snapshot_versions_are_immutable_and_deduplicated(self) -> None:
        deterministic = verify_determinism(self.project)
        validation = validate_pipeline(
            self.project,
            self.result,
            self.analyses,
            deterministic,
        )
        with tempfile.TemporaryDirectory() as temporary:
            out_dir = Path(temporary)
            first = write_snapshot(
                out_dir,
                self.project,
                self.result,
                self.analyses,
                validation,
            )
            self.assertTrue(first.created)
            first_manifest = first.path / "manifest.json"
            first_bytes = first_manifest.read_bytes()
            repeated = write_snapshot(
                out_dir,
                self.project,
                self.result,
                self.analyses,
                validation,
            )
            self.assertFalse(repeated.created)
            self.assertEqual(first.path, repeated.path)
            self.assertEqual(first_bytes, first_manifest.read_bytes())
            self.assertEqual(
                len(list((out_dir / "snapshots").glob("v*"))), 1
            )
            checksum_report = verify_snapshot_checksums(first.path)
            self.assertTrue(checksum_report["passed"], checksum_report)

            change = apply_adjustments(
                self.project,
                [parse_adjustment_spec("light_glow.opacity=0.60")],
            )
            adjusted_result = composite_premultiplied(change.project)
            adjusted_analyses = run_analyses(change.project, adjusted_result)
            local_report, local_arrays = validate_local_recompute(
                self.project, change, adjusted_result
            )
            adjusted_validation = validate_pipeline(
                change.project,
                adjusted_result,
                adjusted_analyses,
                deterministic,
                local_recompute=local_report,
            )
            second = write_snapshot(
                out_dir,
                change.project,
                adjusted_result,
                adjusted_analyses,
                adjusted_validation,
                adjustments=change.records,
                local_recompute=local_report,
                local_arrays=local_arrays,
            )
            self.assertTrue(second.created)
            self.assertNotEqual(first.fingerprint, second.fingerprint)
            self.assertTrue(first.path.exists())
            self.assertTrue(second.path.exists())
            index = json.loads(
                (out_dir / "index.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(index["snapshots"]), 2)
            self.assertEqual(index["latest"]["version"], 2)
            self.assertTrue(verify_snapshot_checksums(second.path)["passed"])
            reused_first = write_snapshot(
                out_dir,
                self.project,
                self.result,
                self.analyses,
                validation,
            )
            self.assertFalse(reused_first.created)
            index = json.loads(
                (out_dir / "index.json").read_text(encoding="utf-8")
            )
            latest = json.loads(
                (out_dir / "latest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(index["latest"]["version"], 2)
            self.assertEqual(latest["version"], 2)


if __name__ == "__main__":
    unittest.main()

