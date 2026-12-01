"""面向业务验收的端到端流程测试。"""

import os
import tempfile
import unittest

import numpy as np

from ship_defect.attention.chunked import (
    build_block_pairs,
    sparse_attention_forward,
)
from ship_defect.data.reports import build_reports, build_window_dataset
from ship_defect.model.layers import DefectExtractor, ModelConfig
from ship_defect.run_experiment import ExperimentConfig, run_experiment
from ship_defect.training.optim import fixed_order
from ship_defect.training.trainer import Trainer
from ship_defect.utils.memory import estimate_attention_bytes


class OnlineSoftmaxTests(unittest.TestCase):
    def test_large_logits_remain_stable(self):
        rng = np.random.default_rng(0)
        # 极大 logits 路径下在线累积不应出现 NaN/Inf
        q = rng.normal(size=(1, 16, 8)) * 20
        k = rng.normal(size=(1, 16, 8)) * 20
        v = rng.normal(size=(1, 16, 8))
        out, cache = sparse_attention_forward(
            q, k, v, block_size=4, window_blocks=1,
            global_idx=np.array([0]), defect_idx=np.array([5]),
        )
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertTrue(np.all(np.isfinite(cache.row_lse)))
        self.assertTrue(np.all(np.isfinite(cache.row_norm)))
        np.testing.assert_allclose(
            cache.weights.sum(axis=-1), np.ones((1, 16)), atol=1e-10
        )

    def test_connection_rules_only_three_sources(self):
        pairs, mask = build_block_pairs(
            seq_len=32, block_size=4, window_blocks=1,
            global_idx=np.array([0]), defect_idx=np.array([13]),
        )
        n_blocks = 8
        special = {0, 3}  # 全局块 0、缺陷块 3
        for qb in range(n_blocks):
            expected = set(range(max(0, qb - 1), min(n_blocks, qb + 2)))
            expected |= special
            actual = {kb for q, kb in pairs if q == qb}
            self.assertEqual(actual, expected)


class MemoryEstimateTests(unittest.TestCase):
    def test_sparse_estimate_scales_with_blocking(self):
        dense = estimate_attention_bytes(
            batch=4, seq_len=48, d_model=32, block_size=8,
            window_blocks=1, n_global=1, n_defect=4, mode="full",
        )
        sparse = estimate_attention_bytes(
            batch=4, seq_len=48, d_model=32, block_size=8,
            window_blocks=1, n_global=1, n_defect=4, mode="sparse",
        )
        self.assertEqual(dense["connected_block_pairs"], 36)
        self.assertLess(sparse["connected_block_pairs"],
                        dense["connected_block_pairs"])
        self.assertLess(sparse["peak_bytes"], dense["peak_bytes"])


class NoSampleDropTests(unittest.TestCase):
    def test_all_windows_consumed_under_tight_budget(self):
        reports = build_reports(4, seed=33)
        windows = build_window_dataset(reports, window_len=24, stride=10)
        cfg = ModelConfig(mode="sparse", block_size=8, window_blocks=1,
                          d_model=16, d_hidden=32, n_layers=1)
        model = DefectExtractor(cfg)
        trainer = Trainer(model, lr=0.02, memory_budget_bytes=120_000,
                          initial_batch_size=8)
        order = fixed_order(len(windows), seed=7)
        trainer.train_epoch(windows, order, 24)
        # 每个批次日志覆盖的样本起点累加应等于全部窗口（无丢弃）
        covered = sum(
            log["micro_batch_size"] for log in trainer.batch_log
        )
        self.assertGreaterEqual(covered, len(windows))
        self.assertTrue(all(log["within_budget"] for log in trainer.batch_log))


class ReproducibilityTests(unittest.TestCase):
    def test_modes_share_initialization(self):
        common = dict(d_model=32, d_hidden=64, n_layers=2,
                      block_size=8, seed=2026)
        sparse = DefectExtractor(ModelConfig(mode="sparse", **common))
        full = DefectExtractor(ModelConfig(mode="full", **common))
        np.testing.assert_array_equal(sparse.embed, full.embed)
        np.testing.assert_array_equal(
            sparse.attn_layers[0].wq, full.attn_layers[0].wq
        )
        np.testing.assert_array_equal(
            sparse.classifier.w, full.classifier.w
        )

    def test_repeated_runs_identical(self):
        out_dir = tempfile.mkdtemp()
        cfg = ExperimentConfig(
            n_train_reports=3, n_val_reports=2, window_len=16, stride=8,
            d_model=12, d_hidden=24, n_layers=1, block_size=4,
            epochs=2, memory_budget_bytes=10 ** 9, output_dir=out_dir,
        )
        r1 = run_experiment(cfg)
        r2 = run_experiment(cfg)
        self.assertEqual(
            r1["sparse"]["loss_curve"], r2["sparse"]["loss_curve"]
        )
        self.assertEqual(
            r1["full"]["final_metrics"], r2["full"]["final_metrics"]
        )


if __name__ == "__main__":
    unittest.main()
