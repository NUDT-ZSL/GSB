from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from aspheric_caustic.attribution import connected_components
from aspheric_caustic.errors import E_INPUT_MISSING, E_SCENE_HASH_MISMATCH, BusinessError
from aspheric_caustic.generation import generate_scene, replace_scene_lights, save_scene
from aspheric_caustic.pipeline import diagnose_scene, incremental_light_update
from aspheric_caustic.storage import load_snapshot


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.scene = generate_scene(
            seed=20261206,
            width=64,
            height=64,
            mesh_grid_n=33,
            defect_count=3,
        )
        save_scene(cls.scene, cls.root / "scene.npz")
        cls.report = diagnose_scene(cls.scene, 0, cls.root, store_initial_directions=True)
        cls.snapshot = cls.report["snapshot"]["snapshot_npz"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_deterministic_scene_and_reference(self) -> None:
        repeat = generate_scene(seed=20261206, width=64, height=64, mesh_grid_n=33, defect_count=3)
        self.assertEqual(self.scene.geometry_hash, repeat.geometry_hash)
        self.assertEqual(self.scene.scene_hash, repeat.scene_hash)
        np.testing.assert_array_equal(
            self.scene.arrays["reference_irradiance"], repeat.arrays["reference_irradiance"]
        )

    def test_analytic_convergence_and_attribution(self) -> None:
        convergence = self.report["convergence"]
        self.assertGreaterEqual(convergence["converged_fraction"], 0.99)
        self.assertLessEqual(convergence["mean_absolute_error"], 0.01)
        self.assertGreater(self.report["sampling"]["resampled_pixels"], 0)
        self.assertTrue(self.report["attribution"]["true_aberration_regions"])
        self.assertTrue(self.report["attribution"]["sampling_noise_regions"])

        known_components = connected_components(
            self.scene.arrays["known_aberration_mask"][0], min_pixels=1
        )
        for component in known_components:
            ys, xs = component[:, 0], component[:, 1]
            self.assertTrue(
                any(
                    int(xs.min()) <= region["bbox_xy"][2]
                    and int(xs.max()) >= region["bbox_xy"][0]
                    and int(ys.min()) <= region["bbox_xy"][3]
                    and int(ys.max()) >= region["bbox_xy"][1]
                    for region in self.report["attribution"]["true_aberration_regions"]
                )
            )

    def test_incremental_equals_full_recompute(self) -> None:
        moved = replace_scene_lights(
            self.scene,
            self.scene.lights.changed(5, delta=(0.05, 0.0, 0.0), intensity_delta=0.08),
        )
        save_scene(moved, self.root / "scene_moved.npz")
        report = incremental_light_update(
            moved,
            0,
            self.snapshot,
            self.root,
            light_index=5,
            run_full_check=True,
        )
        local_full = report["incremental_update"]["local_vs_full"]
        self.assertEqual(local_full["pixel_mismatch_count"], 0)
        self.assertEqual(local_full["sample_count_mismatch_count"], 0)
        self.assertIsNone(local_full["first_difference_xy"])
        self.assertTrue(local_full["exact_pixel_consistency"])

    def test_business_error_codes(self) -> None:
        with self.assertRaises(BusinessError) as context:
            load_snapshot(
                self.snapshot,
                expected_geometry_hash="0" * 64,
                expected_view_index=0,
            )
        self.assertEqual(context.exception.code, E_SCENE_HASH_MISMATCH)

        with self.assertRaises(BusinessError) as context:
            load_snapshot(self.root / "missing" / "snapshot.npz")
        self.assertEqual(context.exception.code, E_INPUT_MISSING)


if __name__ == "__main__":
    unittest.main()
