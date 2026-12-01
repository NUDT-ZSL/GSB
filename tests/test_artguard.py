"""artguard 单元与小型端到端测试（仅依赖 NumPy/Pillow）。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from artguard.codes import BusinessError, E_POSE, E_RECORD_VERSION
from artguard.geometry import look_at_R_wc, project_points
from artguard.imgutil import connected_components
from artguard.keypoints import CameraPose, triangulate_dlt
from artguard.model import build_canonical_model
from artguard.pipeline import compare_recompute_results, recompute_batch, run_inspection
from artguard.pose import estimate_pose
from artguard.store import RecordStore


class MathTests(unittest.TestCase):
    def test_projection_roundtrip_and_pnp(self):
        model = build_canonical_model()
        K = np.array([[1100.0, 0, 640.0], [0, 1100.0, 480.0], [0, 0, 1.0]])
        C = np.array([5.5, 1.7, 6.2])
        R = look_at_R_wc(C, np.array([0.0, 2.8, 0.0]))
        p3 = np.array([kp.xyz for kp in model.points])
        uv, _ = project_points(p3, K, R_wc=R, C=C)
        rng = np.random.default_rng(0)
        pose = estimate_pose(uv + rng.normal(0, 0.2, uv.shape), p3, K, seed=1)
        from artguard.geometry import rotation_angle_deg
        self.assertLess(rotation_angle_deg(pose.R, R), 0.5)
        self.assertLess(np.linalg.norm(pose.C - C), 0.05)
        self.assertLess(pose.rms_px, 0.8)

    def test_pose_failures(self):
        model = build_canonical_model()
        K = np.eye(3) * 1000 + np.array([[0, 0, 320], [0, 0, 240], [0, 0, 0]])
        p3 = np.array([kp.xyz for kp in model.points[:3]])
        uv, _ = project_points(p3, K, R_wc=np.eye(3), C=np.array([0, 0, 8.0]))
        with self.assertRaises(BusinessError) as cm:
            estimate_pose(uv, p3, K, seed=0)
        self.assertEqual(cm.exception.code, E_POSE)

        collinear = np.column_stack([np.arange(8.0), np.zeros(8), np.zeros(8)])
        uv_c = np.column_stack([320 + 1000 * collinear[:, 0] / 8.0, np.full(8, 240.0)])
        with self.assertRaises(BusinessError) as cm:
            estimate_pose(uv_c, collinear, K, seed=0)
        self.assertEqual(cm.exception.code, E_POSE)

    def test_triangulation(self):
        K = np.array([[1000.0, 0, 320.0], [0, 1000.0, 240.0], [0, 0, 1.0]])
        target = np.array([0.3, 2.1, -0.4])
        c1 = np.array([3.0, 1.6, 5.0])
        c2 = np.array([-3.5, 1.8, 4.5])
        r1 = look_at_R_wc(c1, np.array([0, 2.0, 0]))
        r2 = look_at_R_wc(c2, np.array([0, 2.0, 0]))
        uv1, _ = project_points(target[None], K, R_wc=r1, C=c1)
        uv2, _ = project_points(target[None], K, R_wc=r2, C=c2)
        poses = [CameraPose(0, r1, -r1 @ c1, c1, K), CameraPose(1, r2, -r2 @ c2, c2, K)]
        x = triangulate_dlt([uv1[0], uv2[0]], poses)
        self.assertLess(np.linalg.norm(x - target), 1e-6)

    def test_components(self):
        mask = np.zeros((16, 16), bool)
        mask[1:4, 1:4] = True
        mask[10:13, 10:13] = True
        lab, n = connected_components(mask)
        self.assertEqual(n, 2)
        self.assertNotEqual(lab[2, 2], lab[11, 11])

    def test_version_and_baseline_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            store = RecordStore(Path(td) / "store")
            coords = {"KP-001": {"xyz": [0.123456789012345, -0.987654321098765, 3.14159265358979],
                                  "part_id": "P01", "zone_id": "Z_STEEL"}}
            store.set_baseline("B", coords)
            base = store.get_baseline()
            self.assertEqual(base["keypoints"]["KP-001"]["xyz"], coords["KP-001"]["xyz"])
            store.save_batch({"batch_id": "B", "views": [], "keypoints": [], "regions": []})
            bad = store.batches_dir / "bad.json"
            bad.write_text(json.dumps({"batch_id": "bad", "schema_version": 7}), encoding="utf-8")
            with self.assertRaises(BusinessError) as cm:
                store.load_batch("bad")
            self.assertEqual(cm.exception.code, E_RECORD_VERSION)

    def test_compare_tolerance(self):
        local = {"KP-001": {"delta_m": 0.01, "exceed": True, "status": "measured",
                            "measured_xyz": [1.0, 2.0, 3.0]}}
        full = {"KP-001": {"delta_m": 0.01 + 1e-10, "exceed": True, "status": "measured",
                           "measured_xyz": [1.0, 2.0, 3.0]}}
        self.assertEqual(compare_recompute_results(local, full, ["KP-001"]), [])
        full_bad = {"KP-001": {"delta_m": 0.05, "exceed": False, "status": "measured",
                               "measured_xyz": [1.0, 2.0, 3.0]}}
        mm = compare_recompute_results(local, full_bad, ["KP-001"])
        self.assertEqual(len(mm), 1)
        self.assertEqual(mm[0]["kp_id"], "KP-001")


class SegmentMechanismTests(unittest.TestCase):
    def test_clean_render_part_masks_match_projection(self):
        from artguard.render import RenderObject, rasterize, rasterize_part_labels
        from artguard.segment import segment_view

        model = build_canonical_model()
        K = np.array([[1100.0, 0, 640.0], [0, 1100.0, 480.0], [0, 0, 1.0]])
        C = np.array([6.5, 1.8, 6.0])
        R = look_at_R_wc(C, np.array([0.0, 2.6, 0.0]))
        objects = []
        for code, part in enumerate(model.parts, start=1):
            objects.append(RenderObject(
                mesh=part.mesh, label=code, albedo=part.albedo,
                metalness=part.metalness, shininess=part.shininess,
                smooth=part.part_id not in ("P01", "P07"),
            ))
        res = rasterize(objects, R, C, K, 1280, 960, shade=True)
        geo_labels = rasterize_part_labels(model, R, C, K, 1280, 960).labels
        with tempfile.TemporaryDirectory() as td:
            seg = segment_view(res.rgb, model, R, C, K, 0, td, detections=[])
            self.assertEqual(len(seg.stats), 7)
            ious = []
            for pid, stat in seg.stats.items():
                self.assertIn("geometry_projection_coverage", stat["separation_basis"])
                self.assertTrue((Path(td) / seg.files[pid]).exists())
                code = [p.part_id for p in model.parts].index(pid) + 1
                ours = seg.part_masks[pid]
                gt = geo_labels == code
                ious.append(int((ours & gt).sum()) / max(int((ours | gt).sum()), 1))
            self.assertGreater(float(np.mean(ious)), 0.85, msg=f"IoUs={ious}")


class EndToEndMiniTests(unittest.TestCase):
    """生成小型数据集 → 基准/当前批次 → 局部重算一致性。"""

    @classmethod
    def setUpClass(cls):
        from artguard.generate import generate_dataset

        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.base_dir = root / "baseline"
        cls.cur_dir = root / "current"
        cls.store_dir = root / "store"
        generate_dataset(seed=1101, out_dir=cls.base_dir, scenario="baseline",
                         n_good_views=3, with_blocked_view=False, width=960, height=720, supersample=1)
        generate_dataset(seed=2202, out_dir=cls.cur_dir, scenario="current",
                         n_good_views=3, with_blocked_view=False, width=960, height=720, supersample=1)
        cls.store = RecordStore(cls.store_dir)
        cls.base_rec = run_inspection(cls.base_dir, cls.store, batch_id="baseline", role="baseline")
        cls.cur_rec = run_inspection(cls.cur_dir, cls.store, batch_id="current", role="auto")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_baseline_registers_all_views(self):
        statuses = [v["status"] for v in self.base_rec["views"]]
        self.assertEqual(statuses.count("ok"), 3, msg=str(self.base_rec["summary"]))
        for v in self.base_rec["views"]:
            self.assertIsNotNone(v["pose"])
            self.assertLess(v["reprojection_error_px"], 2.0)
            self.assertGreaterEqual(v["match_count"], 6)

    def test_current_has_exceed_and_regions(self):
        self.assertGreaterEqual(self.cur_rec["summary"]["keypoints_exceed"], 1)
        self.assertGreaterEqual(len(self.cur_rec["regions"]), 1)
        ranks = [r["priority_rank"] for r in self.cur_rec["regions"]]
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))
        ratios = [r["max_exceed_ratio"] for r in self.cur_rec["regions"]]
        self.assertEqual(ratios, sorted(ratios, reverse=True))

    def test_part_masks_written(self):
        seg = next(s for s in self.cur_rec["segments"] if s["status"] == "ok")
        for pid, stat in seg["parts"].items():
            mask_path = Path(self.cur_rec["work_dir"]) / seg["files"][pid]
            self.assertTrue(mask_path.exists(), msg=str(mask_path))
            self.assertIn("geometry_projection_coverage", stat["separation_basis"])

    def test_recompute_matches_full(self):
        kps = [k["kp_id"] for k in self.cur_rec["keypoints"][:4]]
        result = recompute_batch(self.store, "current", keypoint_ids=kps)
        self.assertTrue(result["comparison"]["consistent"], msg=json.dumps(result["comparison"]["mismatches"], ensure_ascii=False))
        result_parts = recompute_batch(self.store, "current", part_ids=["P03"])
        self.assertTrue(result_parts["comparison"]["consistent"])
        with self.assertRaises(BusinessError) as cm:
            recompute_batch(self.store, "current", keypoint_ids=["KP-999"])
        self.assertEqual(cm.exception.code, "E_KEYPOINT")


if __name__ == "__main__":
    unittest.main(verbosity=2)
