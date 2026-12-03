from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from beat_align.config import AlignConfig
from beat_align.gradcheck import gradient_check, numerical_gradient
from beat_align.initialization import robust_initial_parameters
from beat_align.objective import evaluate
from beat_align.optimizer import project_scale, run_optimization
from beat_align.persistence import (
    _result_payload,
    compare_runs,
    read_json,
    resume_pipeline,
    run_full_pipeline,
    write_json,
)
from beat_align.report import tolerance_report, truth_comparison
from beat_align.sample import generate_sample


class SampleGeneratorTests(unittest.TestCase):
    def test_deterministic_elementwise(self) -> None:
        cfg = AlignConfig()
        first = generate_sample(cfg)
        second = generate_sample(cfg)
        np.testing.assert_array_equal(first.beats, second.beats)
        np.testing.assert_array_equal(first.frames, second.frames)
        self.assertEqual(first.keyframes, second.keyframes)

    def test_keyframe_record_shape(self) -> None:
        sample = generate_sample(AlignConfig())
        kf = sample.keyframes[0]
        self.assertEqual(
            sorted(kf.keys()),
            [
                "frame_idx",
                "joint_id",
                "joint_xyz",
                "observed_time",
                "segment_id",
                "template_time",
            ],
        )
        self.assertEqual(len(kf["joint_xyz"]), 3)
        beat = sample.beats[0]
        self.assertEqual(beat.shape, (2,))

    def test_zero_intensity_beats_excluded_and_unique(self) -> None:
        sample = generate_sample(AlignConfig())
        self.assertGreater(
            np.count_nonzero(sample.beat_intensities == 0.0), 0
        )
        # 无重复节拍时间
        self.assertEqual(
            np.unique(sample.beat_times).size, sample.beat_times.size
        )
        shift, scale, _ = robust_initial_parameters(sample, AlignConfig())
        ev = evaluate(sample, shift, scale, AlignConfig())
        selected_intensity = sample.beat_intensities[
            ev.selected_beat_index
        ]
        self.assertTrue(np.all(selected_intensity > 0.0))

    def test_embedded_warp_identity(self) -> None:
        sample = generate_sample(AlignConfig())
        for spec in sample.segments:
            expected = (
                spec.embedded_shift
                + spec.embedded_scale * 1.0
            )
            self.assertTrue(np.isfinite(expected))
            self.assertAlmostEqual(
                spec.true_scale, 1.0 / spec.embedded_scale
            )


class GradientTests(unittest.TestCase):
    def test_analytic_matches_central_difference(self) -> None:
        cfg = AlignConfig()
        sample = generate_sample(cfg)
        shift, scale, _ = robust_initial_parameters(sample, cfg)
        report = gradient_check(sample, shift, scale, cfg)
        self.assertEqual(report.status, "OK")
        self.assertEqual(report.failed_paths, [])
        for item in report.items:
            self.assertLessEqual(item.rel_diff, cfg.gradcheck_rel_tol)

    def test_numerical_gradient_is_independent(self) -> None:
        cfg = AlignConfig()
        sample = generate_sample(cfg)
        shift, scale, _ = robust_initial_parameters(sample, cfg)
        value, tied = numerical_gradient(
            sample, shift, scale, cfg, "scale", 0, cfg.gradcheck_eps
        )
        self.assertFalse(tied)
        ev = evaluate(sample, shift, scale, cfg, keep_tape=False)
        self.assertAlmostEqual(
            value, ev.grad_scale[0], delta=cfg.gradcheck_rel_tol
        )

    def test_e_grad_path_reported_on_forced_mismatch(self) -> None:
        cfg = AlignConfig()
        sample = generate_sample(cfg)
        shift, scale, _ = robust_initial_parameters(sample, cfg)
        # 用极小差分阈值强制判定失败，验证 E_GRAD 与参数路径输出
        cfg.gradcheck_rel_tol = 1e-20
        report = gradient_check(sample, shift, scale, cfg)
        self.assertEqual(report.status, "E_GRAD")
        self.assertTrue(report.failed_paths)
        self.assertIn("segments[0].shift", report.failed_paths)

    def test_gradcheck_at_converged_near_zero_point(self) -> None:
        cfg = AlignConfig()
        sample = generate_sample(cfg)
        shift, scale, _ = robust_initial_parameters(sample, cfg)
        result = run_optimization(sample, cfg, shift, scale)
        report = gradient_check(
            sample, result.shift, result.scale, cfg
        )
        self.assertEqual(report.status, "OK")


class OptimizerTests(unittest.TestCase):
    def test_recovers_embedded_truth(self) -> None:
        cfg = AlignConfig()
        sample = generate_sample(cfg)
        shift, scale, _ = robust_initial_parameters(sample, cfg)
        result = run_optimization(sample, cfg, shift, scale)
        self.assertEqual(result.stop_reason, "objective_tol_reached")
        comparison = truth_comparison(sample, result)
        self.assertLess(comparison["max_shift_abs_error"], 1e-4)
        self.assertLess(comparison["max_scale_abs_error"], 1e-4)
        curve = result.convergence_curve()
        self.assertEqual(
            len(curve["total_loss"]), result.iterations
        )
        self.assertTrue(
            all(np.isfinite(curve["grad_norm_all"]))
        )

    def test_scale_projection(self) -> None:
        scale = np.array([0.1, 2.0, 1.0])
        projected, hit = project_scale(scale, (0.5, 1.6))
        np.testing.assert_allclose(
            projected, [0.5, 1.6, 1.0]
        )
        np.testing.assert_array_equal(hit, [True, True, False])

    def test_tolerance_flags_and_not_aligned_status(self) -> None:
        cfg = AlignConfig(
            strong_beat_jitter_std=0.05,
            choreography_tol=0.06,
        )
        sample = generate_sample(cfg)
        shift, scale, _ = robust_initial_parameters(sample, cfg)
        result = run_optimization(sample, cfg, shift, scale)
        quality = tolerance_report(sample, result, cfg)
        if quality["flagged_segments"]:
            self.assertEqual(
                quality["alignment_status"], "needs_manual_tuning"
            )
            for item in quality["flagged_segments"]:
                self.assertGreaterEqual(
                    item["over_tolerance_frame_count"], 1
                )
                self.assertGreater(
                    item["max_abs_deviation"],
                    cfg.choreography_tol,
                )


class PersistenceAndResumeTests(unittest.TestCase):
    def test_full_run_artifacts_and_resume_consistency(self) -> None:
        cfg = AlignConfig()
        with tempfile.TemporaryDirectory() as tmp:
            report_path = Path(tmp) / "report.json"
            sample_path = Path(tmp) / "sample.json"
            payload = run_full_pipeline(
                cfg, report_path, sample_path
            )
            self.assertTrue(report_path.exists())
            self.assertTrue(sample_path.exists())
            on_disk = read_json(report_path)
            self.assertEqual(
                on_disk["gradient_check"]["status"], "OK"
            )
            resumed = resume_pipeline(
                report_path, Path(tmp) / "resumed.json"
            )
            comparison = compare_runs(payload, resumed, cfg)
            self.assertTrue(comparison["consistent"])
            self.assertEqual(
                comparison["max_shift_diff"], 0.0
            )

    def test_json_is_standard_serializable(self) -> None:
        cfg = AlignConfig()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            payload = run_full_pipeline(cfg, path)
            json.loads(path.read_text(encoding="utf-8"))
            ops = {
                node["op"]
                for node in payload["autodiff"]["graph_nodes"]
            }
            self.assertIn("nearest_time", ops)
            self.assertIn("parameter", ops)
            self.assertIn(
                "lowest_index", payload["autodiff"]["tie_break"]
            )
            self.assertTrue(
                payload["autodiff"]["subgradient_rule"]
            )

    def test_split_run_resume_matches_one_shot(self) -> None:
        cfg = AlignConfig()
        sample = generate_sample(cfg)
        shift, scale, init_diag = robust_initial_parameters(
            sample, cfg
        )
        half = cfg.max_iter // 2
        first = run_optimization(
            sample, cfg, shift, scale, max_iter=half
        )
        with tempfile.TemporaryDirectory() as tmp:
            checkpoint = Path(tmp) / "checkpoint.json"
            write_json(
                checkpoint,
                _result_payload(
                    first,
                    sample,
                    cfg,
                    gradient_check(sample, shift, scale, cfg),
                    init_diag,
                ),
            )
            full = run_optimization(sample, cfg, shift, scale)
            full_payload = _result_payload(
                full,
                sample,
                cfg,
                gradient_check(sample, shift, scale, cfg),
                init_diag,
            )
            resumed = resume_pipeline(
                checkpoint, Path(tmp) / "resumed.json"
            )
            comparison = compare_runs(
                full_payload, resumed, cfg
            )
            self.assertTrue(comparison["consistent"])
            self.assertEqual(
                first.iterations + resumed["optimization"][
                    "iterations"
                ],
                full.iterations,
            )


if __name__ == "__main__":
    unittest.main()
