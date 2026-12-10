"""业务要求 2、3：批内次序不变性与边界序列隔离。"""

import torch

from elevator_audit.audit import check_neighbor_isolation, check_order_invariance
from elevator_audit.runners import window_schedule, windowed_forward
from elevator_audit.metrics import evaluate_outputs


def test_order_invariance(cfg, reference, model):
    result = check_order_invariance(
        model, reference["batch"], reference["preds"], cfg)
    assert result["trusted"]
    assert result["max_abs_diff_after_inverse_permute"] <= cfg.r1_abs_tol
    assert result["verdict_mismatches"] == []


def test_permutation_keeps_per_sequence_verdict(cfg, reference, model):
    batch, ref_preds = reference["batch"], reference["preds"]
    perm = list(reversed(range(batch.batch_size)))
    shuffled = batch.permute(perm)
    cuts = window_schedule(batch.max_steps, 17)
    run_a = windowed_forward(model, batch, cuts, snapshots=False)
    run_b = windowed_forward(model, shuffled, cuts, snapshots=False)
    verdicts_a, _ = evaluate_outputs(run_a.preds, ref_preds, batch, cuts, cfg)
    verdicts_b, _ = evaluate_outputs(
        run_b.preds, ref_preds.index_select(0, torch.as_tensor(perm)),
        shuffled, cuts, cfg)
    map_b = {v.seq_id: v.trusted for v in verdicts_b}
    assert all(v.trusted == map_b[v.seq_id] for v in verdicts_a)


def test_neighbor_isolation(cfg, reference, model):
    result = check_neighbor_isolation(
        model, reference["batch"], reference["preds"], cfg)
    assert result["trusted"]
    for detail in result["details"]:
        assert detail["max_abs_diff_vs_full_batch"] <= cfg.r1_abs_tol


def test_empty_sequence_does_not_corrupt_carry(cfg, reference, model):
    batch = reference["batch"]
    empty_rows = [i for i, length in enumerate(batch.lengths.tolist()) if length == 0]
    assert empty_rows
    cuts = window_schedule(batch.max_steps, 8)
    run = windowed_forward(model, batch, cuts, snapshots=True)
    for row in empty_rows:
        for carry in run.snapshots.values():
            assert bool((carry[:, row, :] == 0).all())
