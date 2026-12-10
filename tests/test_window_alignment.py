"""业务要求 1、2、7：任意窗口切分下输出/梯度对齐与逐序列偏差清单。"""

import torch

from elevator_audit.metrics import evaluate_gradients, evaluate_outputs, tensor_relative_error
from elevator_audit.runners import (
    irregular_window_schedule,
    window_schedule,
    windowed_forward,
    windowed_gradients,
)


def test_fixed_windows_match_reference(cfg, reference, model):
    batch, ref_preds = reference["batch"], reference["preds"]
    for window in cfg.window_sizes:
        cuts = window_schedule(batch.max_steps, window)
        run = windowed_forward(model, batch, cuts, snapshots=False)
        verdicts, violations = evaluate_outputs(run.preds, ref_preds, batch, cuts, cfg)
        assert not violations
        assert all(v.trusted for v in verdicts)
        assert max(v.output_abs_max for v in verdicts) <= cfg.r1_abs_tol
        assert max(v.boundary_max for v in verdicts) <= cfg.r1_abs_tol


def test_irregular_windows_match_reference(cfg, reference, model):
    batch, ref_preds = reference["batch"], reference["preds"]
    cuts = irregular_window_schedule(batch.max_steps, cfg.seed + 7)
    run = windowed_forward(model, batch, cuts, snapshots=False)
    _, violations = evaluate_outputs(run.preds, ref_preds, batch, cuts, cfg)
    assert not violations


def test_window_granularity_covers_every_cut_position(cfg, reference, model):
    # 枚举 1..T-1 的所有切点，验证"任意窗口切分位置"
    batch, ref_preds = reference["batch"], reference["preds"]
    for cut in range(1, batch.max_steps):
        run = windowed_forward(model, batch, [cut, batch.max_steps], snapshots=False)
        err = (run.preds - ref_preds).abs().where(
            batch.valid, torch.zeros_like(ref_preds))
        assert float(err.max().item()) <= cfg.r1_abs_tol


def test_windowed_gradients_match_reference(cfg, reference, model):
    batch, ref_grads = reference["batch"], reference["grads"]
    for window in cfg.window_sizes:
        cuts = window_schedule(batch.max_steps, window)
        for micro in cfg.microbatches:
            grads = windowed_gradients(model, batch, cuts, min(micro, batch.batch_size))
            for name, ref_grad in ref_grads.items():
                assert tensor_relative_error(grads[name], ref_grad) <= cfg.r2_rel_tol
            violations = evaluate_gradients(grads, ref_grads, batch, cuts, cfg)
            assert not violations


def test_per_sequence_violations_identify_boundary_and_dimension(cfg, reference, model):
    batch, ref_preds = reference["batch"], reference["preds"]
    cuts = window_schedule(batch.max_steps, 8)
    run = windowed_forward(model, batch, cuts, snapshots=False, corrupt_carry=True)
    _, violations = evaluate_outputs(run.preds, ref_preds, batch, cuts, cfg)
    assert violations
    for violation in violations:
        assert violation.seq_id in batch.seq_ids
        assert violation.dimension == "output"
        assert violation.value > violation.tolerance


def test_invalid_positions_excluded_from_comparison(cfg, reference, model):
    batch, ref_preds = reference["batch"], reference["preds"]
    run = windowed_forward(model, batch, [10, batch.max_steps], snapshots=False)
    _, violations = evaluate_outputs(
        run.preds, ref_preds, batch, [10, batch.max_steps], cfg)
    assert not violations
    assert (~batch.valid).any()
