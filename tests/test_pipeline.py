"""End-to-end and unit tests for the transparent-product studio.

Run with::

    python3 -m unittest discover -s tests -v

The tests regenerate deterministic samples into temporary directories, so
they never depend on pre-existing workspace state.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from studio.compositing import DELTA_E_LIMIT, composite_all
from studio.edge_analysis import analyze_edges
from studio.errors import E_FORMAT, E_INPUT, E_STORAGE, StudioError
from studio.generator import PRODUCTS, generate_product
from studio.inversion import invert, layer_membership
from studio.model import load_sample
from studio.pipeline import run_sample
from studio.storage import compare_versions, verify_version
from studio.validation import score


class StudioTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="studio_test_"))
        self.samples = self.tmp / "samples"
        self.store = self.tmp / "store"
        self.spec = PRODUCTS[0]
        generate_product(self.spec, self.samples, bit_depth=8)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    @property
    def v1_dir(self) -> Path:
        return self.samples / f"{self.spec.product}_v1"

    @property
    def v2_dir(self) -> Path:
        return self.samples / f"{self.spec.product}_v2"


class TestInputValidation(StudioTestBase):
    def test_missing_background_raises_e_input(self) -> None:
        (self.v1_dir / "background.png").unlink()
        with self.assertRaises(StudioError) as ctx:
            load_sample(self.v1_dir)
        self.assertEqual(ctx.exception.code, E_INPUT)
        self.assertTrue(any("background.png" in loc for loc in ctx.exception.locations))

    def test_mask_size_conflict_raises_e_input(self) -> None:
        Image.fromarray(np.zeros((8, 8), dtype=np.uint8), "L").save(self.v1_dir / "mask.png")
        with self.assertRaises(StudioError) as ctx:
            load_sample(self.v1_dir)
        self.assertEqual(ctx.exception.code, E_INPUT)
        self.assertTrue(any("mask.png size" in loc for loc in ctx.exception.locations))

    def test_missing_label_raises_e_input(self) -> None:
        (self.v1_dir / "label.json").unlink()
        with self.assertRaises(StudioError) as ctx:
            load_sample(self.v1_dir)
        self.assertEqual(ctx.exception.code, E_INPUT)

    def test_bit_depth_conflict_raises_e_format(self) -> None:
        label_path = self.v1_dir / "label.json"
        label = json.loads(label_path.read_text())
        label["bit_depth"] = 16
        label_path.write_text(json.dumps(label))
        with self.assertRaises(StudioError) as ctx:
            load_sample(self.v1_dir)
        self.assertEqual(ctx.exception.code, E_FORMAT)


class TestInversionAccuracy(StudioTestBase):
    def test_alpha_and_transmission_recover_ground_truth(self) -> None:
        model = load_sample(self.v2_dir)  # clean re-shoot
        result = invert(model)
        mask = model.mask
        alpha_mae = np.abs(result.alpha[mask] - model.truth_alpha[mask]).mean()
        transmission_mae = np.abs(
            result.transmission[mask] - model.truth_transmission[mask]
        ).mean()
        self.assertLess(alpha_mae, 0.02)
        self.assertLess(transmission_mae, 0.02)

    def test_band_counts_partition_the_silhouette(self) -> None:
        model = load_sample(self.v1_dir)
        result = invert(model)
        self.assertEqual(sum(result.band_counts.values()), int(model.mask.sum()))
        union = np.zeros_like(model.mask)
        for band in result.band_masks.values():
            union |= band
        self.assertTrue(np.array_equal(union, model.mask))

    def test_layer_masks_are_disjoint_and_complete(self) -> None:
        model = load_sample(self.v1_dir)
        result = invert(model)
        layers = layer_membership(result, model.mask)
        self.assertFalse(np.any(layers["transparent"] & layers["translucent"]))
        self.assertTrue(
            np.array_equal(layers["transparent"] | layers["translucent"], model.mask)
        )

    def test_layer_membership_matches_truth_boundary(self) -> None:
        model = load_sample(self.v2_dir)
        result = invert(model)
        layers = layer_membership(result, model.mask)
        from studio.inversion import LAYER_ALPHA_MAX
        truth_transparent = model.truth_alpha < LAYER_ALPHA_MAX
        agreement = (layers["transparent"] == truth_transparent)[model.mask].mean()
        self.assertGreater(agreement, 0.97)


class TestEdgeDetection(StudioTestBase):
    def test_clean_version_has_no_residual_and_no_violation(self) -> None:
        model = load_sample(self.v2_dir)
        result = invert(model)
        edge = analyze_edges(model, result)
        self.assertEqual(edge.residual_mask.sum(), 0)
        self.assertEqual(edge.monotonic_violations, 0)

    def test_defective_halo_is_localized_with_blocks(self) -> None:
        model = load_sample(self.v1_dir)
        result = invert(model)
        edge = analyze_edges(model, result)
        truth_halo = (model.truth_residual > 0.06) & ~model.mask
        self.assertGreater((truth_halo & edge.residual_mask).sum(), 0.9 * truth_halo.sum())
        self.assertTrue(any(b.location == "outer_halo" for b in edge.blocks))
        for block in edge.blocks:
            self.assertGreaterEqual(block.area, 1)
            self.assertGreater(block.mean_strength, 0.0)

    def test_validation_scores_are_strong(self) -> None:
        output = run_sample(self.v1_dir, self.store)
        report = score(output)
        self.assertGreater(report.residual_recall, 0.9)
        self.assertGreater(report.residual_precision, 0.9)
        self.assertGreater(report.monotonic_recall, 0.5)
        self.assertGreater(report.layer_agreement, 0.95)


class TestCompositing(StudioTestBase):
    def test_each_catalog_background_is_composited(self) -> None:
        model = load_sample(self.v1_dir)
        result = invert(model)
        composites = composite_all(model, result)
        self.assertEqual(len(composites), len(model.label.catalog_backgrounds))
        for comp in composites:
            # Outside the silhouette the composite equals the target color.
            self.assertTrue(np.allclose(comp.composite[~model.mask], comp.background[~model.mask]))
            self.assertEqual(comp.delta_e.shape, model.mask.shape)
            self.assertLessEqual(comp.stats["p95"], DELTA_E_LIMIT * 4)


class TestStorageAndReproducibility(StudioTestBase):
    def test_version_write_and_verify_roundtrip(self) -> None:
        run_sample(self.v1_dir, self.store)
        result = verify_version(self.store, f"{self.spec.product}_v1", "v1")
        self.assertTrue(result["verified"])

    def test_tampered_file_is_detected(self) -> None:
        run_sample(self.v1_dir, self.store)
        version = self.store / f"{self.spec.product}_v1"
        alpha = np.asarray(Image.open(version / "alpha.png")).copy()
        alpha[0, 0] = max(alpha[0, 0] + 100, 1)
        Image.fromarray(alpha).save(version / "alpha.png")
        with self.assertRaises(StudioError) as ctx:
            verify_version(self.store, f"{self.spec.product}_v1", "v1")
        self.assertEqual(ctx.exception.code, E_STORAGE)

    def test_rerun_is_byte_reproducible(self) -> None:
        run_sample(self.v1_dir, self.store)
        first = json.loads(
            (self.store / f"{self.spec.product}_v1" / "manifest.json").read_text()
        )["files"]
        run_sample(self.v1_dir, self.store)
        second = json.loads(
            (self.store / f"{self.spec.product}_v1" / "manifest.json").read_text()
        )["files"]
        self.assertEqual(first, second)

    def test_version_comparison_reports_improvement(self) -> None:
        run_sample(self.v1_dir, self.store)
        run_sample(self.v2_dir, self.store)
        delta = compare_versions(self.store, self.spec.product, "v1", "v2")
        self.assertTrue(delta["improved"])
        self.assertLessEqual(delta["residual_pixels_change"], 0)


if __name__ == "__main__":
    unittest.main()
