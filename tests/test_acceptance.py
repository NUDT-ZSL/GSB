"""验收测试：晕渲方向 / 解析遮挡 / 亮度翻倍 / 局部与全量一致 / 建议依据。"""
import math
import shutil
import tempfile
import unittest

import numpy as np

from roadsign import generator, terrain, visibility, night, recommend, local_update


class HillshadeTest(unittest.TestCase):
    def test_direction_with_fixed_plane(self):
        # 坡向90度（下坡朝+x）、坡度30度的平面
        plane = terrain.make_plane((60, 60), 1.0, 30.0, 90.0)
        interior = (slice(5, -5), slice(5, -5))
        lit = terrain.hillshade(plane, 1.0, 90.0, 20.0)    # 太阳在坡向一侧
        away = terrain.hillshade(plane, 1.0, 270.0, 20.0)  # 太阳在背坡一侧
        self.assertGreater(lit["hillshade"][interior].mean(), 0.7)
        self.assertTrue(away["shadow_mask"][interior].all())
        self.assertGreater(lit["hillshade"][interior].mean(),
                           away["hillshade"][interior].mean())

    def test_slope_differences_forward_backward(self):
        plane = terrain.make_plane((10, 10), 2.0, 30.0, 90.0)
        d = terrain.slope_differences(plane, 2.0)
        expected = -math.tan(math.radians(30.0))
        self.assertAlmostEqual(d["dzdx"][5, 5], expected, places=9)
        self.assertAlmostEqual(d["fwd_x"][5, 5], expected, places=9)
        self.assertAlmostEqual(d["bwd_x"][5, 5], expected, places=9)


class OcclusionTest(unittest.TestCase):
    def setUp(self):
        field = np.zeros((20, 200))
        field[:, 40:50] = 10.0
        self.layers = {"base": field, "cutwall": np.zeros_like(field),
                       "vegetation": np.zeros_like(field)}

    def test_first_blocker_position(self):
        r = visibility.march_los(self.layers, 1.0, (0, 10, 2), (100, 10, 3), step=0.5)
        self.assertFalse(r["visible"])
        # 双线性插值使墙缘在 x=39.5 处形成 5m 过渡高度，首个超高采样点为 39.5
        self.assertAlmostEqual(r["blocker"]["x"], 39.5, places=6)
        self.assertEqual(r["blocker"]["type"], "terrain")

    def test_clear_line(self):
        flat = {k: np.zeros((20, 200)) for k in ("base", "cutwall", "vegetation")}
        r = visibility.march_los(flat, 1.0, (0, 10, 2), (100, 10, 3), step=0.5)
        self.assertTrue(r["visible"])

    def test_occluder_layer_classification(self):
        layers = {"base": np.zeros((20, 200)),
                  "cutwall": np.zeros((20, 200)),
                  "vegetation": np.zeros((20, 200))}
        layers["cutwall"][:, 40:50] = 10.0
        r = visibility.march_los(layers, 1.0, (0, 10, 2), (100, 10, 3), step=0.5)
        self.assertEqual(r["blocker"]["type"], "cutwall")
        layers["cutwall"][:, 40:50] = 0.0
        layers["vegetation"][:, 40:50] = 10.0
        r = visibility.march_los(layers, 1.0, (0, 10, 2), (100, 10, 3), step=0.5)
        self.assertEqual(r["blocker"]["type"], "vegetation")


class NightTest(unittest.TestCase):
    def test_analytic_brightness(self):
        self.assertAlmostEqual(night.luminance(200, 20000, 100, 1.0), 400.0)
        self.assertAlmostEqual(night.max_visible_distance(200, 20000, 1.0, 10.0),
                               math.sqrt(400000.0))

    def test_doubling_ra(self):
        l1 = night.luminance(200, 20000, 100, 1.0)
        l2 = night.luminance(400, 20000, 100, 1.0)
        d1 = night.max_visible_distance(200, 20000, 1.0, 10.0)
        d2 = night.max_visible_distance(400, 20000, 1.0, 10.0)
        self.assertGreater(l2, l1)
        self.assertAlmostEqual(l2 / l1, 2.0, places=9)
        self.assertAlmostEqual(d2 / d1, math.sqrt(2.0), places=9)


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.manifest = generator.generate(out_dir=cls.tmp)
        data = generator.load(cls.tmp)
        cls.layers = data["layers"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_deterministic_seed(self):
        other = tempfile.mkdtemp()
        try:
            generator.generate(out_dir=other)
            a = np.load(f"{self.tmp}/total.npy")
            b = np.load(f"{other}/total.npy")
            self.assertTrue(np.array_equal(a, b))
        finally:
            shutil.rmtree(other)

    def test_ground_truth_in_manifest(self):
        gt = self.manifest["ground_truth"]
        self.assertIn("slope", gt)
        self.assertIn("occlusion", gt)
        self.assertIn("brightness", gt)
        self.assertAlmostEqual(gt["brightness"]["expect_luminance"], 400.0)

    def test_local_vs_full_recompute(self):
        sign0 = self.manifest["signs"][0]
        report = local_update.adjust_and_verify(
            self.manifest, self.layers, sign0["id"],
            new_height=sign0["pole_height"] + 1.0)
        self.assertTrue(report["consistent"], str(report["first_divergence"]))
        self.assertIn(sign0["id"], report["affected_sign_ids"])
        self.assertTrue(report["affected_block_ids"])

    def test_ra_adjustment_only_affects_night(self):
        sign0 = self.manifest["signs"][0]
        report = local_update.adjust_and_verify(
            self.manifest, self.layers, sign0["id"], new_ra=sign0["ra"] * 2)
        self.assertTrue(report["consistent"])
        night0 = next(r for r in report["local"]["night"]
                      if r["sign_id"] == sign0["id"])
        self.assertGreater(night0["max_visible_distance"], 0)

    def test_recommendations_have_evidence(self):
        cell = self.manifest["grid"]["cell"]
        vis = visibility.assess_signs(self.layers, cell, self.manifest["signs"],
                                      self.manifest["sight_points"])
        night_res = night.assess_night(self.manifest["signs"],
                                       self.manifest["night"]["headlamp_intensity"])
        recs = recommend.recommend(vis, night_res, self.manifest["signs"],
                                   self.manifest["night"])
        covered = {r["sign_id"] for r in recs}
        self.assertEqual(covered, {s["id"] for s in self.manifest["signs"]})
        for r in recs:
            self.assertIn("evidence", r)
            self.assertTrue(r["evidence"])
            if r["action"] in ("raise", "relocate"):
                self.assertIn("occluder_id", r["evidence"])
            if r["action"] == "retrofilm":
                self.assertEqual(r["evidence"]["threshold_item"],
                                 "night_luminance_threshold")


if __name__ == "__main__":
    unittest.main()
