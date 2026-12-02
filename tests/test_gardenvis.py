"""gardenvis 单元与集成测试（仅依赖 NumPy；集成用例使用小型 nearfield 剖面）。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gardenvis import (  # noqa: E402
    FRUST_CROSSING, FRUST_INSIDE, FRUST_OUTSIDE,
    OCC_FULL, OCC_NONE, OCC_PARTIAL,
    DIFF_REF_OCCLUDED_RETAINED, DIFF_REF_PARTIAL_CULLED, DIFF_REF_VISIBLE_CULLED,
)
from gardenvis.batches import batch_tradeoff_table, organize_batches  # noqa: E402
from gardenvis.config import Config  # noqa: E402
from gardenvis.camera import frustum_planes  # noqa: E402
from gardenvis.diff import build_diff_report, write_diff_csv  # noqa: E402
from gardenvis.engine import PipelineEngine  # noqa: E402
from gardenvis.frustum import classify_spheres  # noqa: E402
from gardenvis.generator import (  # noqa: E402
    MATERIAL_CATALOG, SPECIES_CATALOG, box_occluder, generate_scene,
)
from gardenvis.model import (  # noqa: E402
    REF_OCCLUDED, REF_PARTIAL, REF_VISIBLE,
    CameraView, FrustumResult, OcclusionResult, ReferenceView, Scene,
    VegetationInstances, ViewResult,
)
from gardenvis.occlusion import query_occlusion  # noqa: E402
from gardenvis.pipeline import _compare_results  # noqa: E402
from gardenvis.pyramid import DepthPyramid  # noqa: E402
from gardenvis.rasterize import rasterize_scene  # noqa: E402
from gardenvis.reference import compute_view_reference  # noqa: E402
from gardenvis.snapshot import (  # noqa: E402
    StaleSnapshotError, assert_fresh, compare_snapshots, load_snapshot,
    save_snapshot,
)


def make_instances(centers, radii, species=None, material=None):
    centers = np.asarray(centers, dtype=np.float64)
    n = len(centers)
    return VegetationInstances(
        ids=np.arange(n, dtype=np.int64),
        position=centers.copy(),
        sphere_center=centers.copy(),
        sphere_radius=np.asarray(radii, dtype=np.float64),
        species_id=np.asarray(species if species is not None else np.zeros(n), dtype=np.int32),
        material_id=np.asarray(material if material is not None else np.zeros(n), dtype=np.int32),
        yaw=np.zeros(n), scale=np.ones(n),
        zone_id=np.zeros(n, dtype=np.int32), zone_names=["z"],
        role_id=np.zeros(n, dtype=np.int32), role_names=["r"],
    )


def make_scene(views, occluders, centers, radii, species=None, material=None):
    inst = make_instances(centers, radii, species, material)
    scene = Scene(
        profile="test", seed=1, species_catalog=list(SPECIES_CATALOG),
        material_catalog=list(MATERIAL_CATALOG), instances=inst, views=views,
        occluders=occluders, view_set_id="vtest", occluder_version="otest",
        scene_id="test",
    )
    return scene


def make_wall_rig():
    cam = CameraView("t_v", 0, np.array([0.0, 1.7, 0.0]), np.array([0.0, 1.7, 30.0]),
                     fovy_deg=70.0, near=0.1, far=200.0)
    wall = box_occluder("wall", "测试墙", (0.0, 5.0, 15.0), (20.0, 10.0, 1.0), "#888")
    centers = np.array([
        [0.0, 1.2, 25.0],   # 0 墙后完全遮挡
        [0.0, 16.0, 22.0],  # 1 墙顶以上无遮挡
        [0.0, 2.5, 8.0],    # 2 墙前无遮挡
    ])
    radii = np.array([1.0, 1.2, 1.0])
    scene = make_scene([cam], [wall], centers, radii)
    cfg = Config(query_samples=64, depth_margin=0.05)
    depth = rasterize_scene(cam, [wall], 320, 180)
    pyr = DepthPyramid(depth.depth)
    occ = query_occlusion(cam, centers, radii, pyr, cfg)
    return scene, cam, cfg, pyr, occ


class TestFrustum(unittest.TestCase):
    def test_known_classification_and_degenerate(self):
        cam = CameraView("f", 0, np.array([0.0, 1.7, 0.0]), np.array([0.0, 1.7, 10.0]),
                         fovy_deg=60.0, near=0.25, far=100.0)
        planes = frustum_planes(cam)
        fwd = (cam.target - cam.eye) / np.linalg.norm(cam.target - cam.eye)
        near_center = cam.eye + fwd * cam.near
        centers = np.array([
            [0.0, 1.7, 20.0],       # 深处内部
            [60.0, 1.7, 20.0],      # 侧向完全在外
            [0.0, 1.7, 0.05],       # 近裁剪面之前
            near_center,            # 球心恰在近平面
            [0.0, 1.7, 1.0],        # 巨大近球包裹
            near_center,            # 零半径点在平面上
        ])
        radii = np.array([1.0, 1.0, 0.01, 0.5, 3.0, 0.0])
        res = classify_spheres(cam, centers, radii, eps=1e-9, planes=planes)
        labels = res.labels.tolist()
        self.assertEqual(labels[0], FRUST_INSIDE)
        self.assertEqual(labels[1], FRUST_OUTSIDE)
        self.assertEqual(labels[2], FRUST_OUTSIDE)
        self.assertEqual(labels[3], FRUST_CROSSING)
        self.assertNotEqual(labels[4], FRUST_OUTSIDE)  # 巨大近球保留候选
        self.assertEqual(labels[5], FRUST_CROSSING)
        counts = res.counts()
        self.assertEqual(counts["n_total"], 6)
        self.assertEqual(counts["n_candidate"], 4)

    def test_plane_orientation_matches_corners(self):
        cam = CameraView("c", 0, np.array([10.0, 2.0, -5.0]),
                          np.array([-20.0, 3.0, 40.0]), fovy_deg=55.0)
        planes = frustum_planes(cam)
        # 视锥中心深处点必须在所有平面内侧
        fwd = (cam.target - cam.eye) / np.linalg.norm(cam.target - cam.eye)
        center = cam.eye + fwd * 30.0
        dist = planes[:, :3] @ center + planes[:, 3]
        self.assertTrue(np.all(dist > 0))


class TestPyramidOcclusion(unittest.TestCase):
    def test_wall_rig_labels_and_reference_agreement(self):
        scene, cam, cfg, pyr, occ = make_wall_rig()
        self.assertEqual(occ.labels[0], OCC_FULL)
        self.assertEqual(occ.labels[1], OCC_NONE)
        self.assertEqual(occ.labels[2], OCC_NONE)
        # 墙后实例应在粗层或基础层被确证完全遮挡
        self.assertTrue(occ.term_level[0] >= 0)
        ref = compute_view_reference(scene, cam, cfg, k=48)
        self.assertEqual(int(ref.ref_status[0]), REF_OCCLUDED)
        self.assertIn(int(ref.ref_status[1]), (REF_VISIBLE, REF_PARTIAL))
        self.assertNotEqual(int(ref.ref_status[1]), REF_OCCLUDED)
        self.assertEqual(int(ref.ref_status[2]), REF_VISIBLE)
        # 管线二值保留集合与解析参考一致
        pipe_vis = set(np.flatnonzero(occ.labels != OCC_FULL).tolist())
        ref_vis = set(int(i) for i in ref.visible_ids)
        self.assertEqual(pipe_vis, ref_vis)

    def test_coarse_full_proof_is_sound(self):
        scene, cam, cfg, pyr, occ = make_wall_rig()
        ref = compute_view_reference(scene, cam, cfg, k=48)
        for local, level in enumerate(occ.term_level):
            if int(level) >= 1:
                self.assertEqual(int(ref.ref_status[local]), REF_OCCLUDED)


class TestBatches(unittest.TestCase):
    def test_grouping_chunking_and_tradeoff(self):
        centers = np.zeros((10, 3))
        species = np.array([0, 0, 1, 1, 0, 2, 2, 2, 1, 0])
        material = np.array([0, 0, 1, 1, 0, 0, 1, 1, 1, 0])
        inst = make_instances(centers, np.ones(10), species, material)
        visible = np.arange(10)
        batches, assign = organize_batches("v", inst, visible, max_instances_per_batch=3)
        # 键 (0,0) 有 4 个 → cap3 切 2 批；(1,1) 3 个 → 1；(2,0) 1；(2,1) 2 → 共 5 批
        self.assertEqual(len(batches), 5)
        total = 0
        for b in batches:
            self.assertEqual(b.transforms.shape, (len(b.instance_ids), 7))
            sp = inst.species_id[b.instance_ids]
            ma = inst.material_id[b.instance_ids]
            self.assertTrue(np.all(sp == b.species_id))
            self.assertTrue(np.all(ma == b.material_id))
            total += len(b.instance_ids)
        self.assertEqual(total, 10)
        self.assertEqual(assign.shape[0], 10)
        table = batch_tradeoff_table(inst, visible)
        unbounded = [r for r in table if r["max_instances_per_batch"] == "unbounded"][0]
        self.assertEqual(unbounded["n_batches"], 4)  # 4 个不同键
        cap3 = [r for r in table if r["max_instances_per_batch"] == "1024"][0]
        self.assertGreaterEqual(cap3["n_batches"], unbounded["n_batches"])


class TestDiff(unittest.TestCase):
    def _build(self):
        cam = CameraView("d", 0, np.zeros(3), np.array([0.0, 0.0, 10.0]))
        centers = np.zeros((6, 3))
        inst = make_instances(centers, np.ones(6))
        scene = make_scene([cam], [], centers, np.ones(6))
        fr = FrustumResult(labels=np.full(6, FRUST_INSIDE, dtype=np.int8),
                           signed_distances=np.zeros((6, 6)), plane_names=["p"] * 6)
        occ = OcclusionResult(
            labels=np.array([OCC_FULL, OCC_NONE, OCC_PARTIAL, OCC_FULL,
                             OCC_PARTIAL, OCC_FULL], dtype=np.int8),
            blocked_fraction=np.zeros(6), term_level=np.full(6, -1, dtype=np.int32),
            samples_blocked=np.zeros(6, dtype=np.int32), samples_total=32,
            n_levels=3, coarse_full_ids=np.array([0, 3, 5]), stats={})
        batches, assign = organize_batches("d", inst, np.array([1, 2, 4]), 8192)
        result = ViewResult(
            view_id="d", view_index=0, frustum=fr, occlusion=occ,
            visible_ids=np.array([1, 2, 4]), occluded_ids=np.array([0, 3, 5]),
            batches=batches, batch_assign=assign, occ_contrib=[],
            occluder_version="otest", camera_signature="c",
        )
        ref = ReferenceView(
            view_id="d",
            ref_status=np.array([REF_OCCLUDED, REF_VISIBLE, REF_PARTIAL,
                                 REF_VISIBLE, REF_OCCLUDED, REF_PARTIAL], dtype=np.int8),
            blocked_fraction=np.zeros(6), visible_ids=np.array([1, 2, 5]),
        )
        return scene, result, ref

    def test_three_categories_and_stable_sort(self):
        scene, result, ref = self._build()
        report = build_diff_report(scene, {"d": result}, {"d": ref})
        self.assertEqual(report.totals[DIFF_REF_VISIBLE_CULLED], 1)   # id3
        self.assertEqual(report.totals[DIFF_REF_OCCLUDED_RETAINED], 1)  # id4
        self.assertEqual(report.totals[DIFF_REF_PARTIAL_CULLED], 1)   # id5
        ids_cats = [(r["instance_id"], r["category"]) for r in report.records]
        self.assertEqual(ids_cats, [
            (3, DIFF_REF_VISIBLE_CULLED),
            (4, DIFF_REF_OCCLUDED_RETAINED),
            (5, DIFF_REF_PARTIAL_CULLED),
        ])
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "diff.csv"
            write_diff_csv(report, csv_path)
            import csv
            with csv_path.open(encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0]["instance_id"], "3")


class TestSnapshot(unittest.TestCase):
    def test_roundtrip_version_guard_and_compare(self):
        scene, result, _ = TestDiff()._build()
        cfg = Config()
        with tempfile.TemporaryDirectory() as td:
            d1 = Path(td) / "snap1"
            snap1 = save_snapshot(d1, scene, {"d": result}, cfg_dict=cfg.to_dict(),
                                   run_id="snap1")
            loaded = load_snapshot(d1)
            self.assertEqual(loaded.occluder_version, "otest")
            assert_fresh(loaded, scene)  # 不应抛异常
            # 遮挡体几何版本变化 → 拒绝
            scene.occluders.append(box_occluder("new_wall", "新墙", (0, 0, 5),
                                                 (2, 2, 2), "#888888"))
            scene.refresh_versions()
            with self.assertRaises(StaleSnapshotError):
                assert_fresh(loaded, scene)
            # 新快照与旧快照比较结构
            d2 = Path(td) / "snap2"
            snap2 = save_snapshot(d2, scene, {"d": result}, cfg_dict=cfg.to_dict(),
                                   run_id="snap2")
            comp = compare_snapshots(snap1, snap2)
            self.assertIn("per_view", comp)
            self.assertTrue((d1 / "snapshot.json").exists())


class TestIncrementalEquivalence(unittest.TestCase):
    def test_camera_and_occluder_incremental_matches_full(self):
        cfg = Config(reference_samples=8, query_samples=24)
        scene = generate_scene("nearfield", cfg, compute_reference=False, write=False)
        engine = PipelineEngine(scene, cfg)
        engine.run_all()

        engine.apply_camera_change(
            "n_v0",
            eye=np.array([0.6, 1.72, 0.8]),
            target=np.array([0.4, 1.9, 30.0]),
        )
        plan_b = engine.incremental_update(changed_camera_ids=["n_v0"])
        self.assertEqual(plan_b.affected_views, ["n_v0"])
        fresh_b = PipelineEngine(scene, cfg).run_all()
        self.assertTrue(_compare_results(engine.results, fresh_b, scene)["equivalent"])

        engine.apply_occluder_transform("nf_near_wall",
                                         translation=np.array([6.0, 5.0, 20.0]),
                                         scale=1.2)
        plan_c = engine.incremental_update(changed_occ_ids=["nf_near_wall"])
        self.assertTrue(set(plan_c.affected_views).issubset({v.view_id for v in scene.views}))
        fresh_c = PipelineEngine(scene, cfg).run_all()
        equiv = _compare_results(engine.results, fresh_c, scene)
        self.assertTrue(equiv["equivalent"], msg=str(equiv["per_view"]))


class TestGeneratorDeterminism(unittest.TestCase):
    def test_nearfield_reproducible(self):
        cfg = Config()
        s1 = generate_scene("nearfield", cfg, compute_reference=False, write=False)
        s2 = generate_scene("nearfield", cfg, compute_reference=False, write=False)
        np.testing.assert_array_equal(s1.instances.sphere_center, s2.instances.sphere_center)
        np.testing.assert_array_equal(s1.instances.sphere_radius, s2.instances.sphere_radius)
        self.assertEqual(s1.occluder_version, s2.occluder_version)
        self.assertEqual(len(s1.instances), len(s2.instances))
        self.assertGreaterEqual(len(s1.instances), 1000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
