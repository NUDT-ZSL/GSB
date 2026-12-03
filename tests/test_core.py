"""核心逻辑单元测试：配置校验、合成可复现、量化饱和、整数分块乘、端到端小运行。"""

from __future__ import annotations
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pottery_quant.config import validate_config  # noqa: E402
from pottery_quant.errors import BusinessError  # noqa: E402
from pottery_quant.engine import fp32_reference_scores, rank_scores  # noqa: E402
from pottery_quant.pipeline import execute_run  # noqa: E402
from pottery_quant.quant import (  # noqa: E402
    build_scale_groups,
    compute_group_params,
    quantize_tensor,
)
from pottery_quant.synthetic import generate_matrices  # noqa: E402


def base_config(**overrides):
    raw = {
        "seed": 42,
        "n_artifacts": 24,
        "n_types": 8,
        "feature_blocks": [
            {"name": "curv", "zh": "曲率", "channels": 4,
             "nominal_range": [-1.5, 1.5], "channel_sigma": 0.1},
            {"name": "ratio", "zh": "比例", "channels": 3,
             "nominal_range": [0.5, 1.5], "channel_sigma": 0.06},
        ],
        "type_pairs": [{"a": 1, "b": 2, "perturb": 0.02}],
        "n_hybrid_artifacts": 3,
        "sparsity": {"enabled": True, "ratio": 0.2, "blocks": ["ratio"]},
        "extreme_injection": {"enabled": True, "feature_cells": 3, "weight_cells": 1,
                              "magnitude": 10.0, "derived_seed_offset": 7},
        "bit_width": 8,
        "score_tolerance": 0.2,
        "close_score_gap": 0.4,
        "block_size_candidates": [2, 4, 7],
        "scale_granularities": ["per_channel", "per_block", "merged_adjacent", "global"],
        "primary": {"block_size": 4, "scale_granularity": "per_block"},
        "artifact_batch_size": 8,
        "saturation_diagnostic": {"enabled": True, "calibration_quantile": 0.85,
                                  "granularity": "per_block"},
        "output_dir": "runs",
    }
    raw.update(overrides)
    return validate_config(raw)


class ConfigTests(unittest.TestCase):
    def test_valid_default(self):
        cfg = base_config()
        self.assertEqual(cfg["_total_k"], 7)
        self.assertIn("per_block", cfg["scale_granularities"])

    def test_missing_field_rejected(self):
        raw = {"seed": 1, "block_size_candidates": [4],
               "scale_granularities": ["per_block"], "bit_width": 8}
        with self.assertRaises(BusinessError) as ctx:
            validate_config(raw)
        self.assertEqual(ctx.exception.code, "E_CONFIG_MISSING_FIELD")

    def test_bad_values_rejected(self):
        for patch, code in [
            ({"bit_width": 7}, "E_CONFIG_INVALID_VALUE"),
            ({"block_size_candidates": []}, "E_CONFIG_INVALID_TYPE"),
            ({"scale_granularities": ["nope"]}, "E_CONFIG_INVALID_VALUE"),
            ({"score_tolerance": 0}, "E_CONFIG_INVALID_VALUE"),
        ]:
            raw = {
                "seed": 1, "block_size_candidates": [4],
                "scale_granularities": ["per_block"], "bit_width": 8,
                "score_tolerance": 0.1, **patch,
            }
            with self.assertRaises(BusinessError) as ctx:
                validate_config(raw)
            self.assertEqual(ctx.exception.code, code, patch)


class SyntheticTests(unittest.TestCase):
    def test_reproducible_and_shapes(self):
        cfg = base_config()
        d1 = generate_matrices(cfg)
        d2 = generate_matrices(cfg)
        self.assertEqual(d1.X.shape, (24, 7))
        self.assertEqual(d1.W.shape, (7, 8))
        self.assertTrue(np.array_equal(d1.X, d2.X))
        self.assertTrue(np.array_equal(d1.W, d2.W))
        self.assertTrue(d1.meta["injected_extremes"])
        self.assertTrue(np.all(np.isfinite(d1.X)))

    def test_extreme_injection_changes_absmax(self):
        cfg = base_config()
        d = generate_matrices(cfg)
        ev = [e for e in d.meta["injected_extremes"] if e["tensor"] == "X"]
        self.assertTrue(any(abs(e["value"]) >= 9 for e in ev))


class QuantTests(unittest.TestCase):
    def test_extrema_quant_no_saturation(self):
        cfg = base_config()
        d = generate_matrices(cfg)
        groups = build_scale_groups("per_block", d.blocks)
        params = compute_group_params(d.X, groups, 8, feature_axis=1)
        qt = quantize_tensor(d.X, params, feature_axis=1, tensor_name="X")
        self.assertEqual(qt.events, [])
        self.assertTrue(np.all(qt.codes >= -127) and np.all(qt.codes <= 127))

    def test_quantile_clip_produces_saturation(self):
        cfg = base_config()
        d = generate_matrices(cfg)
        groups = build_scale_groups("per_block", d.blocks)
        params = compute_group_params(d.X, groups, 8, feature_axis=1,
                                      calibration={"mode": "quantile_clip", "quantile": 0.85})
        qt = quantize_tensor(d.X, params, feature_axis=1, tensor_name="X")
        self.assertGreater(len(qt.events), 0)
        e = qt.events[0]
        self.assertIn(e["direction"], ("positive_overflow", "negative_overflow"))
        self.assertGreater(e["truncation_real"], 0.0)

    def test_merge_groups_pool_channels(self):
        cfg = base_config()
        d = generate_matrices(cfg)
        merged = build_scale_groups("merged_adjacent", d.blocks)
        self.assertEqual(len(merged), 1)  # 2 blocks pair -> 1 merged group
        self.assertEqual(len(merged[0]["channels"]), 7)
        glob = build_scale_groups("global", d.blocks)
        self.assertEqual(glob[0]["channels"], list(range(7)))


class EngineTests(unittest.TestCase):
    def test_integer_matmul_matches_group_recompute_and_block_invariance(self):
        cfg = base_config()
        d = generate_matrices(cfg)
        Sfp = fp32_reference_scores(d.X, d.W)
        self.assertTrue(np.allclose(Sfp, d.X.astype(np.float32) @ d.W.astype(np.float32),
                                    atol=1e-5))
        groups = build_scale_groups("per_block", d.blocks)
        xp = compute_group_params(d.X, groups, 8, 1)
        wp = compute_group_params(d.W, groups, 8, 0)
        qx = quantize_tensor(d.X, xp, 1, "X").codes
        qw = quantize_tensor(d.W, wp, 0, "W").codes
        for g in groups:
            g["x_scale"] = next(p["scale"] for p in xp if p["group_id"] == g["group_id"])
            g["w_scale"] = next(p["scale"] for p in wp if p["group_id"] == g["group_id"])
        from pottery_quant.engine import integer_blocked_matmul
        scores_by_bs = {}
        for bs in (2, 4, 7):
            s, trace = integer_blocked_matmul(qx, qw, groups, 8, bs, 8)
            scores_by_bs[bs] = s
            self.assertGreater(trace["stats"]["gemm_calls"], 0)
        self.assertTrue(np.array_equal(scores_by_bs[2], scores_by_bs[4]))
        self.assertTrue(np.array_equal(scores_by_bs[4], scores_by_bs[7]))
        # 显式逐组复算
        rebuilt = np.zeros_like(scores_by_bs[4])
        for g in groups:
            cols = g["channels"]
            rebuilt += (qx[:, cols].astype(np.int64) @ qw[cols, :].astype(np.int64)) \
                .astype(np.float64) * g["x_scale"] * g["w_scale"]
        self.assertTrue(np.allclose(rebuilt, scores_by_bs[4], atol=1e-10))
        order = rank_scores(scores_by_bs[4])
        self.assertEqual(order.shape, (24, 8))
        self.assertTrue(np.all(order[:, 0] == np.argsort(-scores_by_bs[4], axis=1,
                                                           kind="stable")[:, 0]))


class EndToEndTests(unittest.TestCase):
    def test_execute_run_small_config(self):
        with tempfile.TemporaryDirectory(prefix="pq_test_") as tmp:
            cfg = base_config(output_dir=str(Path(tmp) / "runs"))
            result = execute_run(cfg, run_id="unit_smoke", project_root=tmp)
            run_dir = Path(result["run_dir"])
            self.assertTrue((run_dir / "run_manifest.json").exists())
            self.assertTrue((run_dir / "sweep" / "comparison_table.csv").exists())
            self.assertTrue((run_dir / "sweep" / "recommendation.json").exists())
            rec = json.loads((run_dir / "sweep" / "recommendation.json").read_text())
            self.assertIn(rec["winner_id"], {
                f"{g}_bs{bs}" for g in cfg["scale_granularities"]
                for bs in cfg["block_size_candidates"]})
            manifest = json.loads((run_dir / "run_manifest.json").read_text())
            self.assertEqual(manifest["status"], "completed")
            # 重跑同一 run_id 应成功且产物可覆盖
            result2 = execute_run(cfg, run_id="unit_smoke", project_root=tmp)
            self.assertEqual(result2["run_id"], "unit_smoke")


if __name__ == "__main__":
    unittest.main(verbosity=2)
