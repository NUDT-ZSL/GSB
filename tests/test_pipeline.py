#!/usr/bin/env python3
"""隧道串扰解混项目的验收测试套件（仅需 NumPy + 标准库）。

覆盖任务全部 8 条业务要求与验收标准：
  - 确定性样本生成与声明校验
  - E_CHAN / E_DEPTH / E_ALIGN / E_EST / E_REPORT 错误路径
  - 真值矩阵/干净图核对、相关系数下降、噪声放大
  - 边缘细节保持与标记
  - 泄漏阶梯分级严格升级
  - 固定种子双跑逐项一致、CLI 两次运行报告字节一致

直接运行: python3 tests/test_pipeline.py -v
或:       python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tunnel_unmix.config import config_from_dict, load_config  # noqa: E402
from tunnel_unmix.errors import (  # noqa: E402
    AlignError,
    ChanError,
    DepthError,
    EstimationError,
    ReportError,
)
from tunnel_unmix.pipeline import execute_once, run_ladder, run_single  # noqa: E402
from tunnel_unmix.report import validate_report  # noqa: E402
from tunnel_unmix.sample_generator import generate_bundle  # noqa: E402
from tunnel_unmix.validation import load_bundle  # noqa: E402


def mutate_manifest(src_bundle: str, dst_bundle: str, fn) -> str:
    shutil.copytree(src_bundle, dst_bundle)
    path = os.path.join(dst_bundle, "manifest.json")
    with open(path, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    fn(manifest)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
    return dst_bundle


def rewrite_npz(path: str, **overrides) -> None:
    archive = np.load(path)
    arrays = {key: archive[key] for key in archive.files}
    arrays.update(overrides)
    np.savez(path, **arrays)


class SampleGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="tunnel_test_gen_")
        cls.cfg = config_from_dict({"seed": 20261203})
        cls.dir_a = os.path.join(cls.tmp, "bundle_a")
        cls.dir_b = os.path.join(cls.tmp, "bundle_b")
        cls.manifest_a = generate_bundle(cls.cfg, cls.dir_a)
        cls.manifest_b = generate_bundle(cls.cfg, cls.dir_b)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_deterministic_same_seed(self):
        self.assertEqual(self.manifest_a, self.manifest_b)
        za = np.load(os.path.join(self.dir_a, "sample.npz"))
        zb = np.load(os.path.join(self.dir_b, "sample.npz"))
        self.assertEqual(set(za.files), set(zb.files))
        for key in za.files:
            np.testing.assert_array_equal(za[key], zb[key], err_msg=f"数组 {key} 不确定")

    def test_different_seed_changes_sample(self):
        other = config_from_dict({"seed": 999})
        dir_c = os.path.join(self.tmp, "bundle_c")
        generate_bundle(other, dir_c)
        zc = np.load(os.path.join(dir_c, "sample.npz"))
        za = np.load(os.path.join(self.dir_a, "sample.npz"))
        self.assertFalse(np.array_equal(za["scan"], zc["scan"]))

    def test_declarations_and_truth(self):
        m = self.manifest_a
        self.assertGreaterEqual(len(m["channel_ids"]), 4)
        self.assertEqual(len(set(m["channel_ids"])), len(m["channel_ids"]))
        self.assertEqual(m["bit_depth"], 12)
        self.assertEqual(m["bit_depth_max"], 4095)
        self.assertEqual(m["shape"], [256, 384])
        geo = m["geometry"]
        self.assertIn("card_to_scan_offset_px", geo)
        self.assertIn("align_tolerance_px", geo)
        self.assertEqual(len(geo["card_patch_bboxes"]), m["card_patch_count"]
                         if "card_patch_count" in m else 24)
        truth = np.asarray(m["matrix_true"])
        self.assertEqual(truth.shape, (4, 4))
        self.assertTrue(np.all(truth >= 0))
        np.testing.assert_allclose(truth.sum(axis=1), 1.0, atol=1e-12)
        self.assertTrue(np.all(np.diag(truth) > 0.5))
        kinds = {r["kind"] for r in m["regions"]}
        self.assertIn("flat", kinds)
        self.assertIn("edge_band", kinds)
        self.assertIn("water", kinds)
        for region in m["regions"]:
            self.assertEqual(len(region["bbox"]), 4)

    def test_pixel_ranges_match_depth(self):
        z = np.load(os.path.join(self.dir_a, "sample.npz"))
        self.assertTrue(np.issubdtype(z["scan"].dtype, np.integer))
        self.assertLessEqual(int(z["scan"].max()), 4095)
        self.assertGreaterEqual(int(z["scan"].min()), 0)
        self.assertLessEqual(int(z["card"].max()), 4095)


class ValidationErrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="tunnel_test_val_")
        cls.cfg = config_from_dict({})
        cls.bundle = os.path.join(cls.tmp, "valid")
        generate_bundle(cls.cfg, cls.bundle)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_valid_bundle_loads(self):
        sample = load_bundle(self.bundle, self.cfg)
        self.assertEqual(len(sample.channel_ids), 4)
        self.assertEqual(sample.offset_measured, (1, -1))
        self.assertTrue(any(c["check"] == "offset_within_tolerance"
                           for c in sample.validation_checks))

    def test_e_chan_missing_id(self):
        dst = mutate_manifest(
            self.bundle, os.path.join(self.tmp, "missing_id"),
            lambda m: m["channels"][1].update({"id": "  "}))
        with self.assertRaises(ChanError) as ctx:
            load_bundle(dst, self.cfg)
        self.assertEqual(ctx.exception.code, "E_CHAN")
        self.assertIn("channels[1].id", ctx.exception.field)

    def test_e_chan_duplicate_id(self):
        dst = mutate_manifest(
            self.bundle, os.path.join(self.tmp, "dup_id"),
            lambda m: m["channels"][2].update({"id": m["channels"][0]["id"]}))
        with self.assertRaises(ChanError) as ctx:
            load_bundle(dst, self.cfg)
        self.assertEqual(ctx.exception.code, "E_CHAN")
        self.assertIn("重复", ctx.exception.message)

    def test_e_chan_count_mismatch(self):
        def drop_channel(m):
            m["channels"].pop()
            m["channel_ids"] = [c["id"] for c in m["channels"]]
        dst = mutate_manifest(self.bundle, os.path.join(self.tmp, "count"),
                              drop_channel)
        with self.assertRaises(ChanError) as ctx:
            load_bundle(dst, self.cfg)
        self.assertEqual(ctx.exception.code, "E_CHAN")
        self.assertIn("通道数量不一致", ctx.exception.message)

    def test_e_depth_range(self):
        dst = mutate_manifest(
            self.bundle, os.path.join(self.tmp, "depth"),
            lambda m: (m.update({"bit_depth": 8, "bit_depth_max": 255})))
        with self.assertRaises(DepthError) as ctx:
            load_bundle(dst, self.cfg)
        self.assertEqual(ctx.exception.code, "E_DEPTH")
        self.assertIn("CH0_B450", ctx.exception.message)
        self.assertIn("超出 8bit", ctx.exception.message)

    def test_e_align_tolerance_exceeded(self):
        dst = mutate_manifest(
            self.bundle, os.path.join(self.tmp, "align_tol"),
            lambda m: m["geometry"].update({"align_tolerance_px": 0.01}))
        with self.assertRaises(AlignError) as ctx:
            load_bundle(dst, self.cfg)
        self.assertEqual(ctx.exception.code, "E_ALIGN")
        self.assertIn("实测 [1, -1]", ctx.exception.message)
        self.assertIn("align_tolerance_px", ctx.exception.field)

    def test_e_align_declared_offset_mismatch(self):
        dst = mutate_manifest(
            self.bundle, os.path.join(self.tmp, "align_off"),
            lambda m: m["geometry"].update({"card_to_scan_offset_px": [9, 0]}))
        with self.assertRaises(AlignError) as ctx:
            load_bundle(dst, self.cfg)
        self.assertEqual(ctx.exception.code, "E_ALIGN")
        self.assertIn("card_to_scan_offset_px", ctx.exception.field)

    def test_e_align_shape_mismatch(self):
        dst = mutate_manifest(
            self.bundle, os.path.join(self.tmp, "shape"),
            lambda m: m.update({"shape": [200, 300]}))
        with self.assertRaises(AlignError) as ctx:
            load_bundle(dst, self.cfg)
        self.assertEqual(ctx.exception.code, "E_ALIGN")


class FullRunAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="tunnel_test_run_")
        cls.out = os.path.join(cls.tmp, "default_run")
        cls.cfg = config_from_dict({"output_dir": cls.out})
        cls.report = run_single(cls.cfg)
        cls.result = execute_once(cls.cfg, os.path.join(cls.out, "sample"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_report_file_and_validation(self):
        path = os.path.join(self.out, "report.json")
        self.assertTrue(os.path.isfile(path))
        with open(path, "r", encoding="utf-8") as handle:
            on_disk = json.load(handle)
        validate_report(on_disk)
        self.assertEqual(on_disk["seed"], 20261203)
        self.assertTrue(os.path.isfile(os.path.join(self.out, "report.md")))
        self.assertTrue(os.path.isfile(os.path.join(self.out, "tables",
                                                    "grading_list.csv")))
        for cid in self.report["sample"]["channel_ids"]:
            self.assertTrue(os.path.isfile(
                os.path.join(self.out, "images",
                             f"corrected_ch{self.report['sample']['channel_ids'].index(cid)}_{cid}.pgm")))

    def test_matrix_matches_ground_truth(self):
        est = self.report["estimation"]
        err = est["matrix_element_error"]
        self.assertLess(err["max_abs"], 0.02, f"矩阵最大元素误差过大: {err}")
        self.assertLess(err["mean_abs"], 0.005)
        self.assertLess(est["gain_abs_error_max"], 0.02)
        self.assertLess(est["condition_number_raw"],
                        est["condition_limit"])
        self.assertGreater(est["condition_number_raw"], 1.0)
        self.assertEqual(len(est["elementwise"]), 16)
        for row in est["elementwise"]:
            self.assertGreaterEqual(row["abs_error"], 0.0)

    def test_estimated_matrix_constraints(self):
        matrix = np.asarray(self.result.est.matrix)
        self.assertTrue(np.all(matrix >= -1e-12))
        np.testing.assert_allclose(matrix.sum(axis=1), 1.0, atol=1e-10)

    def test_unmix_clipping_and_truncation_counts(self):
        unmix = self.report["unmix"]
        trunc = unmix["truncated_pixels"]
        self.assertEqual(trunc["total"],
                         sum(trunc["per_channel"]))
        self.assertLessEqual(trunc["total"],
                             trunc["total_possible_channel_pixels"])
        corrected = self.result.unmix.corrected_u16
        self.assertTrue(np.all(corrected >= 0))
        self.assertTrue(np.all(corrected <= 4095))
        self.assertGreater(unmix["lambda_value"], 0.0)
        strengths = [row["strength"] for row in unmix["regularization_tradeoff"]]
        self.assertIn(unmix["regularization_strength"], strengths)
        zero = next(row for row in unmix["regularization_tradeoff"]
                     if row["strength"] == 0.0)
        self.assertAlmostEqual(zero["removal_rate"], 1.0, places=6)

    def test_flat_correlation_significantly_drops(self):
        flat_regions = {rid: st for rid, st in
                         self.report["statistics"]["regions"].items()
                         if st["kind"] == "flat"}
        self.assertEqual(len(flat_regions), 3)
        reductions = []
        for rid, stat in flat_regions.items():
            self.assertEqual(len(stat["correlation_pairs"]), 6)
            for pair in stat["correlation_pairs"]:
                self.assertLess(abs(pair["r_after"]), abs(pair["r_before"]) + 1e-9,
                                msg=f"{rid} {pair['pair']} 相关未下降")
                reductions.append(pair["abs_reduction"])
                self.assertIsNotNone(pair["r_clean"])
        self.assertGreater(float(np.mean(reductions)), 0.15)

    def test_noise_amplification_reasonable(self):
        amps = []
        for rid, stat in self.report["statistics"]["regions"].items():
            if stat["kind"] != "flat":
                continue
            for row in stat["noise"]:
                self.assertGreater(row["noise_amplification"], 0.0)
                amps.append(row["noise_amplification"])
        self.assertLess(max(amps), 1.5)
        self.assertLess(float(np.mean(amps)), 1.35)

    def test_statistics_by_region_and_pair(self):
        regions = self.report["statistics"]["regions"]
        self.assertGreaterEqual(len(regions), 10)
        for rid, stat in regions.items():
            self.assertEqual(len(stat["correlation_pairs"]), 6)
            self.assertEqual(len(stat["noise"]), 4)

    def test_edge_detail_preserved_and_worst_segment_reported(self):
        edge = self.report["edge"]
        self.assertFalse(edge["flagged"], "默认配置下边缘不应被标记")
        self.assertLess(edge["max_contrast_drop"],
                        edge["contrast_drop_limit"])
        worst = edge["worst_contrast_drop"]
        for key in ("segment_id", "bbox", "channel",
                    "contrast_before", "contrast_after",
                    "contrast_drop_ratio"):
            self.assertIn(key, worst)
        self.assertEqual(len(worst["bbox"]), 4)
        self.assertGreater(edge["detail_preservation_contrast_vs_clean"], 0.9)
        self.assertGreater(edge["detail_preservation_gradient_vs_clean"], 0.9)

    def test_tight_edge_limit_marks_region_and_grades(self):
        cfg = config_from_dict({
            "output_dir": os.path.join(self.tmp, "edge_flag"),
            "edge": {"contrast_drop_limit": 0.01},
            "grading": {"edge_L1": 0.01, "edge_L2": 0.02, "edge_L3": 0.05},
        })
        report = run_single(cfg)
        self.assertTrue(report["edge"]["flagged"])
        self.assertIsNotNone(report["edge"]["flag_reason"])
        edge_entries = [e for e in report["grading"]["entries"]
                        if e["edge_contrast_drop"] is not None]
        self.assertTrue(edge_entries)

    def test_grading_list_fields_and_default_level(self):
        grading = self.report["grading"]
        self.assertGreaterEqual(grading["total_flagged_entries"], 1)
        self.assertEqual(grading["max_grade"], "L1")
        for entry in grading["entries"]:
            for key in ("channel", "region_id", "bbox", "residual_leak",
                        "grade", "grade_level", "reasons"):
                self.assertIn(key, entry)
            self.assertIn(entry["grade"], ("L1", "L2", "L3"))
        self.assertEqual(sum(grading["grade_counts"].values()),
                         grading["total_flagged_entries"])

    def test_reproducibility_item_by_item(self):
        repro = self.report["reproducibility"]
        self.assertTrue(repro["double_run"])
        self.assertTrue(repro["identical"])
        self.assertNotEqual(repro["run_a_digest"], "")
        for item in repro["item_by_item"]:
            self.assertTrue(item["equal"], msg=f"复现项不一致: {item['item']}")


class LadderMonotonicTests(unittest.TestCase):
    def test_leak_ladder_grades_strictly_rise(self):
        cfg = load_config(os.path.join(ROOT, "configs", "leak_ladder.json"))
        tmp = tempfile.mkdtemp(prefix="tunnel_test_ladder_")
        self.addCleanup(shutil.rmtree, tmp, True)
        cfg["output_dir"] = os.path.join(tmp, "ladder")
        ladder = run_ladder(cfg)
        levels = [step["max_grade_level"] for step in ladder["steps"]]
        self.assertEqual(levels, sorted(levels))
        self.assertTrue(ladder["strictly_rising_grades"],
                        msg=f"阶梯级别未严格升高: {levels}")
        self.assertEqual(levels, [1, 2, 3])
        for step in ladder["steps"]:
            self.assertTrue(os.path.isfile(
                os.path.join(cfg["output_dir"], step["report"])))


class ReportGuardAndCliTests(unittest.TestCase):
    def test_e_est_condition_limit_reported(self):
        tmp = tempfile.mkdtemp(prefix="tunnel_test_est_")
        self.addCleanup(shutil.rmtree, tmp, True)
        cfg = config_from_dict({
            "output_dir": os.path.join(tmp, "est"),
            "estimation": {"condition_limit": 1.0}})
        with self.assertRaises(EstimationError) as ctx:
            run_single(cfg)
        self.assertEqual(ctx.exception.code, "E_EST")
        self.assertIn("condition_number", ctx.exception.details)
        self.assertGreater(ctx.exception.details["condition_number"], 1.0)

    def test_report_range_violation_exits_with_partial(self):
        tmp = tempfile.mkdtemp(prefix="tunnel_test_rep_")
        self.addCleanup(shutil.rmtree, tmp, True)
        cfg = config_from_dict({
            "output_dir": os.path.join(tmp, "bad_report"),
            "fault_inject": {"report_range_violation": True}})
        with self.assertRaises(ReportError) as ctx:
            run_single(cfg)
        self.assertEqual(ctx.exception.code, "E_REPORT")
        self.assertTrue(os.path.isfile(
            os.path.join(tmp, "bad_report", "report.partial.json")))
        self.assertTrue(os.path.isfile(
            os.path.join(tmp, "bad_report", "images",
                         "corrected_ch0_CH0_B450.pgm")))

    def test_cli_two_runs_report_byte_identical(self):
        tmp = tempfile.mkdtemp(prefix="tunnel_test_cli_")
        self.addCleanup(shutil.rmtree, tmp, True)
        script = os.path.join(ROOT, "run_pipeline.py")
        d1 = os.path.join(tmp, "a")
        d2 = os.path.join(tmp, "b")
        for out in (d1, d2):
            proc = subprocess.run(
                [sys.executable, script, "--config",
                 os.path.join(ROOT, "configs", "default.json"),
                 "--out", out],
                capture_output=True, text=True, cwd=ROOT)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        with open(os.path.join(d1, "report.json"), "rb") as h:
            bytes_a = h.read()
        with open(os.path.join(d2, "report.json"), "rb") as h:
            bytes_b = h.read()
        self.assertEqual(bytes_a, bytes_b)

    def test_cli_inspect_error_code(self):
        tmp = tempfile.mkdtemp(prefix="tunnel_test_inspect_")
        self.addCleanup(shutil.rmtree, tmp, True)
        cfg = config_from_dict({})
        valid = os.path.join(tmp, "valid")
        generate_bundle(cfg, valid)
        bad = mutate_manifest(
            valid, os.path.join(tmp, "bad_align"),
            lambda m: m["geometry"].update({"align_tolerance_px": 0.01}))
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "run_pipeline.py"),
             "--inspect", bad],
            capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("E_ALIGN", proc.stderr)

    def test_cli_report_fault_nonzero_exit(self):
        tmp = tempfile.mkdtemp(prefix="tunnel_test_clifault_")
        self.addCleanup(shutil.rmtree, tmp, True)
        cfg_path = os.path.join(tmp, "fault_config.json")
        with open(cfg_path, "w", encoding="utf-8") as handle:
            json.dump({
                "output_dir": os.path.join(tmp, "fault_out"),
                "fault_inject": {"report_missing_field": True},
            }, handle)
        proc = subprocess.run(
            [sys.executable, os.path.join(ROOT, "run_pipeline.py"),
             "--config", cfg_path],
            capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(proc.returncode, 4)
        self.assertIn("E_REPORT", proc.stderr)
        self.assertTrue(os.path.isfile(
            os.path.join(tmp, "fault_out", "report.partial.json")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
