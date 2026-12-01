import unittest

import numpy as np

from ship_defect.data.reports import (
    WindowBuildDiagnostic,
    build_reports,
    build_window_dataset,
    windowize_report,
)
from ship_defect.data.vocab import LABEL2ID, TOKEN2ID
from ship_defect.model.layers import DefectExtractor, ModelConfig
from ship_defect.run_experiment import ExperimentConfig, run_experiment
from ship_defect.training.metrics import gold_event_keys, predicted_event_keys
from ship_defect.training.optim import collate, fixed_order
from ship_defect.training.trainer import Trainer, fit_budget
from ship_defect.utils.errors import (
    E_BUDGET_TOO_SMALL,
    E_EMPTY_PARAGRAPH,
    E_NO_DEFECT_TOKEN,
    E_REPORT_TOO_LONG,
    ShipDefectError,
)


class DataTests(unittest.TestCase):
    def test_reports_are_reproducible(self):
        a = build_reports(5, seed=42)
        b = build_reports(5, seed=42)
        self.assertEqual(
            [r.all_tokens() for r in a], [r.all_tokens() for r in b]
        )
        self.assertTrue(all(len(r.events) >= 0 for r in a))

    def test_windows_fixed_length_and_boundaries(self):
        reports = build_reports(2, seed=1)
        windows = build_window_dataset(reports, window_len=20, stride=8)
        self.assertTrue(all(len(w.token_ids) == 20 for w in windows))
        self.assertTrue(all(0 in w.global_pos for w in windows))
        # 边界与缺陷位置都在有效令牌范围内
        for w in windows:
            self.assertTrue(np.all(w.boundary_pos < len(w.token_ids)))
            self.assertTrue(np.all(w.defect_pos < w.attention_mask.sum()))

    def test_overlap_event_dedup(self):
        reports = build_reports(3, seed=8)
        windows = build_window_dataset(reports, window_len=16, stride=4)
        gold = gold_event_keys(windows)
        # 用真实标签构造预测，事件键必须与 gold 完全一致（去重生效）
        preds = []
        for w in windows:
            pred = w.labels.copy()
            preds.append(pred)
        pred_keys = predicted_event_keys(windows, np.stack(preds))
        self.assertEqual(pred_keys, gold)

    def test_no_defect_window_diagnostic_and_strict_error(self):
        # 小 stride + 短窗口在多报告数据上稳定产生无缺陷窗口
        reports = build_reports(6, seed=2)
        windows = build_window_dataset(reports, window_len=10, stride=3)
        self.assertGreaterEqual(WindowBuildDiagnostic.last_no_defect_windows, 0)
        self.assertGreater(WindowBuildDiagnostic.last_no_defect_windows, 0)
        # 严格模式下无缺陷窗口直接抛业务错误码
        with self.assertRaises(ShipDefectError) as ctx:
            build_window_dataset(reports, 10, 3, allow_no_defect=False)
        self.assertEqual(ctx.exception.code, E_NO_DEFECT_TOKEN)

    def test_empty_paragraph_error(self):
        reports = build_reports(1, seed=3)
        reports[0].paragraphs.append([])
        with self.assertRaises(ShipDefectError) as ctx:
            windowize_report(reports[0], window_len=16, stride=8)
        self.assertEqual(ctx.exception.code, E_EMPTY_PARAGRAPH)

    def test_too_long_report_error(self):
        reports = build_reports(1, seed=4, min_paras=14, max_paras=14)
        with self.assertRaises(ShipDefectError) as ctx:
            windowize_report(reports[0], 16, 8, max_tokens=5)
        self.assertEqual(ctx.exception.code, E_REPORT_TOO_LONG)


class TrainingTests(unittest.TestCase):
    def _tiny_data(self):
        reports = build_reports(4, seed=21)
        windows = build_window_dataset(reports, window_len=16, stride=8)
        return windows

    def test_budget_shrinks_batch_instead_of_dropping(self):
        windows = self._tiny_data()
        cfg = ModelConfig(mode="sparse", block_size=4, window_blocks=1,
                          d_model=12, d_hidden=24, n_layers=1)
        model = DefectExtractor(cfg)
        bs_big, _ = fit_budget(model, windows, 16, 10 ** 9, 8)
        bs_small, _ = fit_budget(model, windows, 16, 60_000, 8)
        self.assertEqual(bs_big, 8)
        self.assertLess(bs_small, 8)

    def test_budget_too_small_raises(self):
        windows = self._tiny_data()
        cfg = ModelConfig(mode="full", d_model=12, d_hidden=24, n_layers=1)
        model = DefectExtractor(cfg)
        with self.assertRaises(ShipDefectError) as ctx:
            fit_budget(model, windows, 16, 1, 8)
        self.assertEqual(ctx.exception.code, E_BUDGET_TOO_SMALL)

    def test_loss_decreases_and_f1_defined(self):
        windows = self._tiny_data()
        cfg = ModelConfig(mode="sparse", block_size=4, window_blocks=1,
                          d_model=12, d_hidden=24, n_layers=1)
        model = DefectExtractor(cfg)
        trainer = Trainer(model, lr=0.05, memory_budget_bytes=10 ** 9,
                          initial_batch_size=8)
        order = fixed_order(len(windows), seed=99)
        first = trainer.train_epoch(windows, order, 16)
        for _ in range(8):
            last = trainer.train_epoch(windows, order, 16)
        self.assertLess(last, first)
        metrics = trainer.evaluate(windows)
        self.assertGreaterEqual(metrics["f1"], 0.0)
        self.assertIn("tp", metrics)

    def test_same_init_and_order_for_both_modes(self):
        windows = self._tiny_data()
        order = fixed_order(len(windows), seed=5)
        sparse = DefectExtractor(ModelConfig(mode="sparse", seed=11,
                                             d_model=12, d_hidden=24,
                                             n_layers=1))
        full = DefectExtractor(ModelConfig(mode="full", seed=11,
                                           d_model=12, d_hidden=24,
                                           n_layers=1))
        np.testing.assert_array_equal(sparse.embed, full.embed)
        np.testing.assert_array_equal(
            sparse.attn_layers[0].wq, full.attn_layers[0].wq
        )
        np.testing.assert_array_equal(order, fixed_order(len(windows), seed=5))


class EndToEndTests(unittest.TestCase):
    def test_run_experiment_outputs_consistent_report(self, tmp_path=None):
        import tempfile
        out_dir = tempfile.mkdtemp()
        cfg = ExperimentConfig(
            n_train_reports=4, n_val_reports=2, window_len=16, stride=8,
            d_model=12, d_hidden=24, n_layers=1, block_size=4,
            window_blocks=1, epochs=3, memory_budget_bytes=10 ** 9,
            initial_batch_size=8, output_dir=out_dir,
        )
        result = run_experiment(cfg)
        sparse, full = result["sparse"], result["full"]
        # 稀疏模式显存峰值不高于全注意力
        self.assertLessEqual(
            sparse["peak_memory_bytes"], full["peak_memory_bytes"]
        )
        # F1 在合法区间，检查点非空
        for r in (sparse, full):
            self.assertTrue(0.0 <= r["final_metrics"]["f1"] <= 1.0)
            self.assertGreater(
                __import__("os").path.getsize(r["checkpoint"]), 0
            )


if __name__ == "__main__":
    unittest.main()
