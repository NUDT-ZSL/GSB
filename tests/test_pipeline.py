"""覆盖 8 项业务要求与 E_FLAT/E_REG/E_SEQ 的端到端单元测试。"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import unittest

import numpy as np

from irburst.config import (
    CompositeConfig, FlatFieldConfig, PipelineConfig,
    RegistrationConfig, SequenceConfig,
)
from irburst.errors import E_FLAT, E_REG, E_SEQ, FlatFieldError
from irburst.flatfield import correct_event
from irburst.generator import generate_dataset, vignette_gain
from irburst.pipeline import run_pipeline
from irburst.registration import estimate_shift_with_plate
from irburst.sequence import SequenceFrame, build_segments
from irburst.utils import load_png, sha256_file, warp_translate


class PipelineTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="irburst_")
        self.work = os.path.join(self.tmp, "work")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_generator_deterministic(self) -> None:
        first = generate_dataset(os.path.join(self.tmp, "a"))
        second = generate_dataset(os.path.join(self.tmp, "b"))
        self.assertEqual(first["seed"], second["seed"])
        paths_a = [os.path.join(self.tmp, "a", f["frame_png"])
                   for f in first["frames"]]
        paths_b = [os.path.join(self.tmp, "b", f["frame_png"])
                   for f in second["frames"]]
        for pa, pb in zip(paths_a, paths_b):
            self.assertEqual(sha256_file(pa), sha256_file(pb))
        manifest_a = open(os.path.join(self.tmp, "a", "truth",
                                       "truth_manifest.json"), "rb").read()
        manifest_b = open(os.path.join(self.tmp, "b", "truth",
                                       "truth_manifest.json"), "rb").read()
        self.assertEqual(manifest_a, manifest_b)
        # 真值位移为整数且逐帧单调
        for event_id in {f["event_id"] for f in first["frames"]}:
            frames = [f for f in first["frames"]
                      if f["event_id"] == event_id]
            xs = [f["shift_x"] for f in frames]
            steps = {xs[i + 1] - xs[i] for i in range(len(xs) - 1)}
            self.assertEqual(len(steps), 1)
            self.assertTrue(all(isinstance(v, int) for v in xs))

    def test_02_flat_field_cap_and_residual(self) -> None:
        manifest = generate_dataset(os.path.join(self.work, "dataset"))
        event = manifest["frames"][:8]
        raw = [load_png(os.path.join(self.work, "dataset", f["frame_png"]))
               .astype(np.float64) / 255.0 for f in event]
        cfg = FlatFieldConfig()
        result = correct_event(raw, [f["frame_id"] for f in event],
                               cfg, manifest["gain_peak"])
        cap = cfg.gain_cap_ratio * manifest["gain_peak"]
        self.assertLessEqual(result.gain_peak_estimate, cap + 1e-9)
        self.assertLess(result.residual, cfg.residual_threshold)

        # 人为压坏一帧的照明场，触发 E_FLAT
        broken = [f.copy() for f in raw]
        broken[3] *= np.linspace(0.2, 1.6, broken[3].shape[1])[None, :]
        bad_cfg = FlatFieldConfig(residual_threshold=0.001)
        with self.assertRaises(FlatFieldError) as ctx:
            correct_event(broken, [f["frame_id"] for f in event],
                          bad_cfg, manifest["gain_peak"], strict=True)
        self.assertEqual(ctx.exception.code, E_FLAT)

    def test_03_phase_correlation_accuracy_and_range(self) -> None:
        rng = np.random.default_rng(7)
        reference = rng.normal(0.4, 0.12, (96, 128))
        cfg = RegistrationConfig(window="hann", upsample_factor=8,
                                 max_search_range=8.0)
        for sy, sx in [(2, 3), (-1.25, 2.75), (0.5, -3.0)]:
            moving = warp_translate(reference, sy, sx)
            estimate = estimate_shift_with_plate(reference, moving, "T", cfg)
            self.assertLessEqual(abs(estimate.shift_y - sy), 1.0 / 8 + 1e-6)
            self.assertLessEqual(abs(estimate.shift_x - sx), 1.0 / 8 + 1e-6)

        # 窗函数可切换
        for window in ("hann", "hamming", "rect"):
            estimate = estimate_shift_with_plate(
                reference, warp_translate(reference, 2.0, 3.0), "T",
                RegistrationConfig(window=window),
            )
            self.assertEqual((estimate.coarse_y, estimate.coarse_x), (2, 3))

        # 超出最大搜索范围 -> E_REG
        from irburst.errors import RegistrationError
        with self.assertRaises(RegistrationError) as ctx:
            estimate_shift_with_plate(
                reference, warp_translate(reference, 11.0, 0.0), "T", cfg
            )
        self.assertEqual(ctx.exception.code, E_REG)

    def test_04_mask_iou_and_keyframe(self) -> None:
        report = run_pipeline(self.work)
        for event in report["events"]:
            self.assertGreaterEqual(event["mask"]["iou"],
                                    CompositeConfig().iou_threshold)
            self.assertTrue(event["identifiability"]["identifiable"])
            self.assertTrue(os.path.exists(os.path.join(
                self.work, "output", "keyframes",
                f"{event['event_id']}.png")))

    def test_05_sequence_segments_and_e_seq(self) -> None:
        report = run_pipeline(self.work)
        self.assertTrue(report["segments"]["pass"])
        self.assertTrue(report["segments"]["monotonic_ticks"])

        frames = [
            SequenceFrame("F1", "E1", "C01", 10, "h1", 0.5, 2.0),
            SequenceFrame("F2", "E1", "C01", 12, "h2", 0.6, 2.1),
            SequenceFrame("F3", "E1", "C01", 11, "h3", 0.7, 2.2),
        ]
        segments, repairs, errors = build_segments(
            frames, SequenceConfig(max_gap_ticks=5))
        self.assertEqual(errors, [])
        self.assertTrue(any(r["type"] == "regression_reorder"
                            for r in repairs))
        ticks = segments[0]["frames"]
        self.assertEqual([f["tick"] for f in ticks], [10, 11, 12])

        # 同 tick 且内容不同 -> E_SEQ
        conflict = frames + [
            SequenceFrame("F4", "E1", "C01", 12, "different", 0.8, 2.3)]
        _, _, seq_errors = build_segments(
            conflict, SequenceConfig(max_gap_ticks=5))
        self.assertTrue(any(e.code == E_SEQ for e in seq_errors))

    def test_06_storage_versioning_and_reuse(self) -> None:
        run_pipeline(self.work)
        db = os.path.join(self.work, "irburst.db")
        conn = sqlite3.connect(db)
        first_versions = conn.execute(
            "SELECT event_id, version FROM keyframe_versions").fetchall()
        self.assertTrue(first_versions)
        # 第二次重放：内容未变，应复用且不新增版本
        run_pipeline(self.work)
        reused = conn.execute(
            "SELECT DISTINCT reused FROM runs").fetchall()
        self.assertIn((1,), reused)
        second_versions = conn.execute(
            "SELECT event_id, version FROM keyframe_versions").fetchall()
        self.assertEqual(first_versions, second_versions)
        conn.close()

    def test_07_diagnostic_sheets(self) -> None:
        run_pipeline(self.work)
        sheets = os.listdir(os.path.join(self.work, "output", "diagnostics"))
        self.assertTrue(any(s.endswith("_sheet.png") for s in sheets))
        for name in sheets:
            self.assertGreater(
                os.path.getsize(os.path.join(
                    self.work, "output", "diagnostics", name)), 0)

    def test_07b_end_to_end_e_reg_via_tiny_range(self) -> None:
        # 把最大搜索范围压到比相机微抖还小，严格模式下流水线应抛出 E_REG
        from irburst.errors import RegistrationError
        tight = PipelineConfig(
            registration=RegistrationConfig(max_search_range=0.0))
        with self.assertRaises(RegistrationError) as ctx:
            run_pipeline(os.path.join(self.tmp, "tight"), tight, strict=True)
        self.assertEqual(ctx.exception.code, E_REG)

    def test_08_replay_byte_identical(self) -> None:
        run_pipeline(os.path.join(self.tmp, "run_a"))
        run_pipeline(os.path.join(self.tmp, "run_b"))
        for root_dir, _, files in os.walk(os.path.join(
                self.tmp, "run_a", "output")):
            for name in files:
                if name.endswith(".db"):
                    continue
                rel = os.path.relpath(root_dir, os.path.join(
                    self.tmp, "run_a", "output"))
                other = os.path.join(self.tmp, "run_b", "output", rel, name)
                self.assertTrue(os.path.exists(other))
                self.assertEqual(
                    sha256_file(os.path.join(root_dir, name)),
                    sha256_file(other),
                    msg=f"重放不一致: {rel}/{name}",
                )


if __name__ == "__main__":
    unittest.main()
