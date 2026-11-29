from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from archviz.analysis import geometry_regions
from archviz.cache import CacheEntry, CacheEntrySet
from archviz.cli import main as cli_main
from archviz.edits import apply_edit
from archviz.errors import ArchvizError
from archviz.generator import generate_demo_scene
from archviz.io import read_json
from archviz.pipeline import (
    analyze_state,
    build_render_state,
    incremental_edit,
)
from archviz.scene import load_scene, scene_from_dict


class ArchvizIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.scene_path = generate_demo_scene(
            cls.root / "scene",
            seed=424242,
            resolution=(24, 32),
        )
        cls.scene = load_scene(cls.scene_path)
        cls.state = build_render_state(cls.scene)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_all_views_have_preview_and_composition_stats(self) -> None:
        self.assertEqual(len(self.state.views), len(self.scene.cameras))
        for camera in self.scene.cameras:
            rendered = self.state.views[camera.id]
            self.assertEqual(rendered.final_display.shape, (*self.scene.resolution, 3))
            self.assertTrue(np.all(np.isfinite(rendered.final_display)))
            stats = rendered.stats
            self.assertEqual(
                stats["cache_hits"] + stats["cache_misses"],
                stats["surface_pixels"],
            )
            self.assertEqual(stats["probe_fallback_pixels"], stats["cache_misses"])

    def test_deterministic_cache_query_and_thresholds(self) -> None:
        entry = CacheEntry(
            entry_id=0,
            view_id="view",
            x=0,
            y=0,
            position=np.array([0.0, 0.0, 0.0]),
            normal=np.array([0.0, 1.0, 0.0]),
            mesh_id="mesh",
            material_id="material",
            irradiance=np.array([1.0, 2.0, 3.0]),
            seed=1,
        )
        cache = CacheEntrySet([entry], radius=0.25, normal_degrees=20.0)
        hit, _ = cache.query("view", np.array([0.02, 0.0, -0.01]), entry.normal)
        self.assertIs(hit, entry)
        miss_distance, _ = cache.query(
            "view", np.array([2.0, 0.0, 0.0]), entry.normal
        )
        self.assertIsNone(miss_distance)
        rotated = np.array([0.0, 0.0, 1.0])
        miss_normal, _ = cache.query("view", np.zeros(3), rotated)
        self.assertIsNone(miss_normal)

    def test_probe_weights_normalize_and_invalid_probes_degrade(self) -> None:
        camera = self.scene.cameras[0]
        gbuffer = self.state.gbuffers[camera.id]
        ys, xs = np.nonzero(gbuffer.hit)
        point = gbuffer.position[int(ys[len(ys) // 2]), int(xs[len(xs) // 2])]
        interpolation = self.state.probes.interpolate(point)
        self.assertAlmostEqual(float(interpolation.weights.sum()), 1.0, places=12)
        self.assertTrue(np.all(np.isfinite(interpolation.irradiance)))

        invalid = np.argwhere(~self.state.probes.valid)
        if len(invalid):
            index = tuple(int(value) for value in invalid[0])
            degraded = self.state.probes.interpolate(self.state.probes.positions[index])
            self.assertAlmostEqual(float(degraded.weights.sum()), 1.0, places=12)
            self.assertIn(degraded.method, {"nearest-legal", "trilinear"})

    def test_geometry_regions_are_exclusive_and_complete(self) -> None:
        camera = self.scene.cameras[0]
        masks = geometry_regions(self.scene, self.state.gbuffers[camera.id])
        total = sum(int(mask.sum()) for mask in masks.values())
        self.assertEqual(total, self.scene.height * self.scene.width)
        self.assertFalse(np.any(masks["furniture_edge"] & masks["wall_corner"]))
        self.assertFalse(np.any(masks["furniture_edge"] & masks["open_area"]))
        self.assertFalse(np.any(masks["wall_corner"] & masks["open_area"]))

    def test_analysis_outputs_heatmap_and_region_metrics(self) -> None:
        analyses = analyze_state(self.state, require_reference=True)
        self.assertEqual(set(analyses), {camera.id for camera in self.scene.cameras})
        for analysis in analyses.values():
            self.assertEqual(
                analysis.heatmap_rgb.shape,
                (*self.scene.resolution, 3),
            )
            region_pixels = sum(
                metric["pixel_count"] for metric in analysis.metrics["regions"].values()
            )
            self.assertEqual(region_pixels, self.scene.height * self.scene.width)

    def test_material_edit_local_equals_full_and_invalidation_matches(self) -> None:
        edit = {
            "type": "material_diffuse",
            "material_id": "mat_wall",
            "diffuse": [0.9, 0.82, 0.66],
        }
        local, full, _, _, report = incremental_edit(self.scene, edit)
        for camera in self.scene.cameras:
            np.testing.assert_array_equal(
                local.views[camera.id].final_display,
                full.views[camera.id].final_display,
            )
        self.assertTrue(report["local_vs_full"]["matches_exactly"])
        self.assertTrue(report["invalidation_match"])
        self.assertTrue(report["affected_view_match"])
        self.assertEqual(
            report["invalidated_entry_ids"],
            report["actual_changed_entry_ids"],
        )
        self.assertEqual(
            report["invalidated_probe_indices"],
            report["actual_changed_probe_indices"],
        )

    def test_light_edit_local_equals_full_and_invalidation_matches(self) -> None:
        edit = {
            "type": "light",
            "light_id": "ceiling_softbox",
            "position": [0.3, 2.92, 0.15],
            "intensity": 4.0,
        }
        local, full, _, _, report = incremental_edit(self.scene, edit)
        for camera in self.scene.cameras:
            np.testing.assert_array_equal(
                local.views[camera.id].final_display,
                full.views[camera.id].final_display,
            )
        self.assertTrue(report["local_vs_full"]["matches_exactly"])
        self.assertTrue(report["invalidation_match"])
        self.assertTrue(report["affected_view_match"])
        self.assertEqual(report["missing_views"], [])
        self.assertEqual(report["extra_views"], [])

    def test_invalid_scene_errors_are_stable(self) -> None:
        raw = read_json(self.scene_path)
        cases = [
            (
                "diffuse",
                lambda scene: scene["materials"]["mat_wall"].__setitem__(
                    "diffuse", [1.2, 0.0, 0.0]
                ),
                "E_MATERIAL_DIFFUSE_RANGE",
                "$.materials.mat_wall.diffuse",
            ),
            (
                "light",
                lambda scene: scene["lights"][0].__setitem__("intensity", -1.0),
                "E_LIGHT_INTENSITY_NEGATIVE",
                "$.lights[0].intensity",
            ),
            (
                "spacing",
                lambda scene: scene.__setitem__("probe_spacing", 0.0),
                "E_PROBE_SPACING_INVALID",
                "$.probe_spacing",
            ),
            (
                "cameras",
                lambda scene: scene.__setitem__("cameras", []),
                "E_CAMERA_SEQUENCE_EMPTY",
                "$.cameras",
            ),
        ]
        for name, mutate, code, field in cases:
            with self.subTest(name=name):
                candidate = json.loads(json.dumps(raw))
                mutate(candidate)
                with self.assertRaises(ArchvizError) as caught:
                    scene_from_dict(candidate, self.scene_path)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(caught.exception.field, field)

    def test_edit_missing_material_is_rejected(self) -> None:
        with self.assertRaises(ArchvizError) as caught:
            apply_edit(
                self.scene,
                {
                    "type": "material_diffuse",
                    "material_id": "missing",
                    "diffuse": [0.5, 0.5, 0.5],
                },
            )
        self.assertEqual(caught.exception.code, "E_EDIT_MATERIAL_NOT_FOUND")
        self.assertEqual(caught.exception.field, "$.edit.material_id")

    def test_invalid_edit_does_not_touch_existing_output(self) -> None:
        output = self.root / "existing-out"
        output.mkdir()
        sentinel = output / "sentinel.txt"
        sentinel.write_text("untouched", encoding="utf-8")
        bad_edit = self.root / "bad_edit.json"
        bad_edit.write_text(
            json.dumps(
                {
                    "type": "material_diffuse",
                    "material_id": "not_present",
                    "diffuse": [0.3, 0.3, 0.3],
                }
            ),
            encoding="utf-8",
        )
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli_main(
                [
                    "incremental",
                    "--scene",
                    str(self.scene_path),
                    "--edit",
                    str(bad_edit),
                    "--out",
                    str(output),
                ]
            )
        self.assertEqual(code, 2)
        self.assertTrue(sentinel.exists())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "untouched")
        self.assertEqual(sorted(path.name for path in output.iterdir()), ["sentinel.txt"])


if __name__ == "__main__":
    unittest.main()
