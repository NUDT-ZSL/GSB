from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from cascade_shadow_demo.cascade import compute_split_plan
from cascade_shadow_demo.config import config_from_dict, config_to_dict
from cascade_shadow_demo.diagnostics import build_text_grids
from cascade_shadow_demo.io_utils import read_csv
from cascade_shadow_demo.pipeline import run_pipeline
from cascade_shadow_demo.scene import build_scene
from cascade_shadow_demo.snapshot import SnapshotStore
from cascade_shadow_demo.verification import verify_incremental, verify_snapshot_roundtrip

ROOT = Path(__file__).resolve().parents[1]


def fast_config(tmpdir: Path) -> object:
    config = config_from_dict(
        {
            "seed": 20261203,
            "frame_index": "key",
            "output_dir": str(tmpdir / "run"),
            "save_snapshot": False,
            "render": {
                "width": 320,
                "height": 240,
                "pcf_taps": 24,
                "pcf_radius_world": 0.032,
                "pcf_radius_max_texels": 8.0,
            },
            "cascades": {
                "count": 4,
                "min_resolution": 128,
                "max_resolution": 1024,
                "budget_pixels": 1_572_864,
                "budget_mode": "shared_pool",
                "transition_width": 0.38,
                "metric_percentile": 95.0,
            },
            "seams": {
                "luminance_tolerance": 0.10,
                "stripe_tolerance": 0.12,
                "diagnostic_cols": 72,
                "diagnostic_rows": 22,
            },
        }
    )
    return config


class SceneConstructionTests(unittest.TestCase):
    def test_deterministic_scene_and_required_samples(self) -> None:
        first = build_scene(20261203)
        second = build_scene(20261203)
        self.assertEqual(first.key_frame_index, second.key_frame_index)
        self.assertEqual(len(first.tea_distribution), 240)
        self.assertGreaterEqual(
            first.depth_samples["near_dense_rolling"]["count"],
            first.depth_samples["far_sparse_baking"]["count"] * 2,
        )
        self.assertIn("rouxing_machine", first.equipment_bounds)
        self.assertIn("baking_box", first.equipment_bounds)
        rolling_size = first.equipment_bounds["rouxing_machine"]["size"]
        baking_size = first.equipment_bounds["baking_box"]["size"]
        self.assertGreater(rolling_size[0], 1.0)
        self.assertGreater(baking_size[0], 1.0)
        self.assertEqual(len(first.track.frames), 32)
        for mesh_a, mesh_b in zip(first.meshes, second.meshes):
            np.testing.assert_array_equal(mesh_a.vertices, mesh_b.vertices)
            np.testing.assert_array_equal(mesh_a.faces, mesh_b.faces)


class PipelineGeometryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="csm-test-"))
        self.scene = build_scene(20261203)
        self.config = fast_config(self.tmp)
        self.output = run_pipeline(
            self.config,
            scene=self.scene,
            output_dir=self.tmp / "run",
            save_snapshot=False,
            write_scene_input=False,
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_outputs_and_split_geometry(self) -> None:
        out = self.output.output_dir
        for name in [
            "split_table.csv",
            "allocation_table.csv",
            "seam_metrics.json",
            "diagnostic.txt",
            "diagnostic_grid.txt",
            "frame_shadow.png",
            "shadow_factor.png",
            "diagnostic_overlay.png",
            "trajectory_split.csv",
            "cache_manifest.json",
        ]:
            self.assertTrue((out / name).exists(), f"missing {name}")
        for cascade_id in range(4):
            self.assertTrue((out / "shadow_maps" / f"cascade_{cascade_id}_depth.png").exists())
            self.assertTrue((out / "shadow_maps" / f"cascade_{cascade_id}_depth.npy").exists())
            self.assertTrue((out / "shadow_maps" / f"cascade_{cascade_id}_pcf.png").exists())

        rows = read_csv(out / "split_table.csv")
        self.assertEqual(len(rows), 4)
        boundaries = self.output.plan.boundaries
        for row in rows:
            cid = int(row["cascade_id"])
            self.assertAlmostEqual(float(row["near_depth"]), boundaries[cid], places=10)
            self.assertAlmostEqual(float(row["far_depth"]), boundaries[cid + 1], places=10)
            self.assertLess(float(row["near_depth"]), float(row["far_depth"]))
        self.assertTrue(np.all(np.diff(boundaries) > 0))

        for band in self.output.plan.bands:
            self.assertGreaterEqual(band.overlap_near, boundaries[band.boundary_index - 1])
            self.assertLessEqual(band.overlap_far, boundaries[band.boundary_index + 1])

    def test_allocation_respects_floor_budget_and_dense_direction(self) -> None:
        allocation = self.output.allocation
        used = 0
        for item in allocation.items:
            self.assertGreaterEqual(item.resolution, self.config.cascades.min_resolution)
            self.assertEqual(item.resolution_width, item.resolution_height)
            self.assertGreater(item.pixel_error_estimate, 0.0)
            used += item.resolution * item.resolution
        self.assertLessEqual(used, self.config.cascades.budget_pixels)
        self.assertEqual(allocation.used_budget_pixels, used)

        samples = self.scene.depth_samples
        near_depth = samples["near_dense_rolling"]["median"]
        far_depth = samples["far_sparse_baking"]["median"]
        near_id = int(np.clip(np.digitize(near_depth, self.output.plan.boundaries[1:-1]), 0, 3))
        far_id = int(np.clip(np.digitize(far_depth, self.output.plan.boundaries[1:-1]), 0, 3))
        near_resolution = allocation.items[near_id].resolution
        far_resolution = allocation.items[far_id].resolution
        self.assertGreaterEqual(near_resolution, far_resolution)

    def test_diagnostic_grid_matches_metrics(self) -> None:
        grids = self.output.grids
        self.assertEqual(len(grids["coverage_grid"].splitlines()), self.config.seams.diagnostic_rows)
        self.assertEqual(len(grids["seam_grid"].splitlines()), self.config.seams.diagnostic_rows)
        for line in grids["coverage_grid"].splitlines():
            self.assertEqual(len(line), self.config.seams.diagnostic_cols)
        pair_ids = {metric["pair_id"] for metric in self.output.seam_report.metrics}
        for cell in grids["hotspot_cells"]:
            self.assertIn(cell["pair_id"], pair_ids)
            self.assertGreaterEqual(cell["grid_row"], 0)
            self.assertLess(cell["grid_row"], self.config.seams.diagnostic_rows)
            self.assertGreaterEqual(cell["grid_col"], 0)
            self.assertLess(cell["grid_col"], self.config.seams.diagnostic_cols)


class IncrementalAndSnapshotTests(unittest.TestCase):
    def test_incremental_matches_full_recompute(self) -> None:
        with tempfile.TemporaryDirectory(prefix="csm-verify-") as tmp:
            report = verify_incremental(20261203, Path(tmp) / "verification")
        self.assertTrue(report["comparison"]["passes_within_tolerance"], report)
        self.assertEqual(
            report["budget_incremental_cache"]["rerasterized_cascades"], [1]
        )
        self.assertEqual(
            report["budget_incremental_cache"]["reused_cascades"], [0, 2, 3]
        )
        self.assertEqual(
            report["transition_incremental_cache"]["rerasterized_cascades"], []
        )
        self.assertEqual(
            report["transition_incremental_cache"]["reused_cascades"], [0, 1, 2, 3]
        )

    def test_snapshot_dedupe_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="csm-snap-") as tmp:
            report = verify_snapshot_roundtrip(20261203, Path(tmp) / "snapshot_check")
        self.assertTrue(report["passes"], report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
