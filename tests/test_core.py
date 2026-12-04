"""Core math + end-to-end acceptance tests for FoldBench."""
from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest

from foldbench.config import load_config
from foldbench.diagnose import diagnose
from foldbench.edits import (mutate_crease_angle, mutate_crease_coord,
                            shift_art_region)
from foldbench.folding import compare_panel_results, run_full_fold
from foldbench.generator import build_sample_spec, render_flat_image
from foldbench.geometry import (BendField, band_profile, crease_frame,
                                fold_intensity, fold_perp_scale)
from foldbench.incremental import IncrementalRecomputer
from foldbench.verify import run_acceptance


class TestGeometry(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()

    def test_crease_frame_points_into_each_side(self):
        crease = {"id": "C", "kind": "vertical", "p0": [580, 320], "p1": [580, 920]}
        left_panel = {"bbox": [300, 320, 580, 920]}
        right_panel = {"bbox": [580, 320, 860, 920]}
        frame_l = crease_frame(crease, left_panel["bbox"])
        frame_r = crease_frame(crease, right_panel["bbox"])
        u, v = frame_l.to_uv((440, 620))
        self.assertAlmostEqual(u, 300.0, places=6)
        self.assertAlmostEqual(v, 140.0, places=6)  # 580 - 440
        u2, v2 = frame_r.to_uv((720, 620))
        self.assertAlmostEqual(u2, 300.0, places=6)
        self.assertAlmostEqual(v2, 140.0, places=6)  # 720 - 580
        self.assertAlmostEqual(frame_l.crease_length, 600.0, places=6)

    def test_band_profile_and_intensity(self):
        self.assertAlmostEqual(band_profile(0.0, 95.0), 1.0, places=9)
        self.assertAlmostEqual(band_profile(95.0, 95.0), 0.0, places=9)
        self.assertAlmostEqual(band_profile(200.0, 95.0), 0.0, places=9)
        bm = self.cfg["bend_model"]
        self.assertAlmostEqual(fold_intensity(90.0, bm), 1.0, places=9)
        self.assertAlmostEqual(fold_intensity(180.0, bm), 0.0, places=9)
        self.assertAlmostEqual(fold_perp_scale(90.0, 0.004), 1.0, places=9)
        self.assertAlmostEqual(fold_perp_scale(84.0, 0.004), 1.024, places=9)

    def test_bend_strain_direction_and_mapping(self):
        crease = {"id": "C", "fold_angle_deg": 90.0}
        region = {"kind": "cross_crease"}
        bend = BendField.for_registration(self.cfg, crease, region, center_u=300.0,
                                          enabled=True)
        # At the crease line v=0 the along stretch factor is 1 + strain*intensity.
        _, v_map = bend.map_uv(300.0, 0.0, 1.0)
        self.assertAlmostEqual(v_map, bend.drift, places=6)  # drift shift at crease
        u_map, _ = bend.map_uv(300.0, 0.0, 1.0)
        self.assertAlmostEqual(u_map, 300.0, places=6)  # centered anchor stays
        # Local along derivative equals 1 + g(v).
        eps = 1e-4
        up, _ = bend.map_uv(301.0, 10.0, 1.0)
        um, _ = bend.map_uv(299.0, 10.0, 1.0)
        derivative = (up - um) / 2.0
        expected = 1.0 + bend.strain * bend.profile(10.0)
        self.assertAlmostEqual(derivative, expected, places=5)


class TestGeneratorAndMetrics(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.spec = build_sample_spec(self.cfg)
        self.image = render_flat_image(self.spec, self.cfg)
        self.fold = run_full_fold(self.spec, self.cfg, self.image)
        self.defects = diagnose(self.fold, self.cfg["tolerances"])

    def test_deterministic_output(self):
        spec2 = build_sample_spec(self.cfg)
        self.assertEqual(json.dumps(self.spec, sort_keys=True, ensure_ascii=False),
                         json.dumps(spec2, sort_keys=True, ensure_ascii=False))
        img2 = render_flat_image(spec2, self.cfg)
        import io
        b1 = io.BytesIO(); self.image.save(b1, format="PNG")
        b2 = io.BytesIO(); img2.save(b2, format="PNG")
        self.assertEqual(b1.getvalue(), b2.getvalue())

    def test_truth_residuals(self):
        for panel in self.fold["panels"].values():
            for mark in panel["marks"]:
                raw = next(m for m in self.spec["marks"] if m["id"] == mark["mark_id"])
                if not any(raw.get("injected_shift_xy", [0, 0])):
                    self.assertLess(mark["residual_px"], 1e-6, mark["mark_id"])
        injected = [m for m in self.spec["marks"] if m["id"] in ("M_P0_A", "M_P0_B")]
        self.assertEqual(len(injected), 2)
        for raw in injected:
            mark = next(m for p in self.fold["panels"].values() for m in p["marks"]
                        if m["mark_id"] == raw["id"])
            self.assertAlmostEqual(mark["residual_px"], raw["expected_residual_px"], places=3)

    def test_three_layouts_classification(self):
        regs = {m["reg_id"]: m for p in self.fold["panels"].values()
                for m in p["registrations"]}
        cross = [r for r in regs.values() if r["region_id"] == "ART_CROSS"]
        self.assertEqual({r["panel_id"] for r in cross}, {"P0", "P1"})
        tol = self.cfg["tolerances"]
        for row in cross:
            self.assertGreater(row["stretch_u"], 1 + tol["stretch_ratio"])
            self.assertGreater(abs(row["offset_v_px"]), tol["offset_px"])
        near = regs["ART_NEAR@P2/CV2"]
        self.assertAlmostEqual(near["offset_u_px"], 16.0, places=6)
        self.assertGreater(near["offset_u_px"], tol["offset_px"])
        corner = [r for r in regs.values() if r["region_id"] == "ART_CORNER"]
        self.assertEqual(len(corner), 6)
        self.assertIn("ART_CORNER@P0/CV1", regs)
        self.assertIn("ART_CORNER@P0/HT0", regs)
        classes = {d["class"] for d in self.defects}
        self.assertEqual(classes, {"offset", "stretch", "residual"})

    def test_incremental_matches_full_after_edits(self):
        spec = copy.deepcopy(self.spec)
        image = render_flat_image(spec, self.cfg)
        cache = run_full_fold(spec, self.cfg, image)["panels"]
        steps = [
            lambda: mutate_crease_coord(spec, "CV1", 592.0),
            lambda: mutate_crease_angle(spec, "CV2", 84.0),
            lambda: shift_art_region(spec, "ART_CROSS", 6.0, 0.0),
        ]
        for mutate in steps:
            change = mutate()
            image = render_flat_image(spec, self.cfg)
            engine = IncrementalRecomputer(self.cfg, spec, image, cache=cache)
            result = engine.recompute([change])
            comp = result["comparison"]
            self.assertTrue(comp["consistent"], msg=json.dumps(comp, default=str)[:2000])
            self.assertIsNone(comp["first_mismatch_panel"])
            cache = result["panels"]

    def test_compare_detects_tampered_panel(self):
        panel = self.fold["panels"]["P0"]
        tampered = copy.deepcopy(panel)
        tampered["preview_hash"] = "deadbeef"
        report = compare_panel_results(panel, tampered)
        self.assertFalse(report["match"])
        self.assertFalse(report["pixel_equal"])


class TestAcceptanceRunner(unittest.TestCase):
    def test_full_acceptance_passes(self):
        with tempfile.TemporaryDirectory(prefix="fb_test_") as work:
            report = run_acceptance(load_config(), work_dir=work)
        failed = [c for c in report["checks"] if not c["ok"]]
        self.assertEqual(failed, [], msg="\n".join(
            f"{c['cid']}: {c['detail']}" for c in failed))
        self.assertTrue(report["passed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
