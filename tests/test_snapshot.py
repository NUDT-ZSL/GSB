"""业务要求 6：快照稳定性与恢复续推。"""

import torch

from elevator_audit.audit import check_snapshots
from elevator_audit.runners import resume_from_snapshot, window_schedule, windowed_forward
from elevator_audit.snapshot import (
    load_snapshot,
    save_snapshot,
    snapshots_elementwise_stable,
    take_snapshot,
)


def test_snapshot_repeat_stable_and_resume(cfg, reference, model, tmp_path):
    result = check_snapshots(
        model, reference["batch"], reference["preds"], cfg, str(tmp_path))
    assert result["trusted"]
    assert result["repeat_fingerprint_equal"]
    assert result["resume_max_abs_error"] <= cfg.snapshot_abs_tol
    assert result["reload_stable"]


def test_snapshot_can_chain_across_multiple_windows(cfg, reference, model):
    batch, ref_preds = reference["batch"], reference["preds"]
    cuts = window_schedule(batch.max_steps, 16)
    run = windowed_forward(model, batch, cuts, snapshots=True)
    for cut, carry in list(run.snapshots.items())[1:]:
        if cut >= batch.max_steps:
            continue
        resumed = resume_from_snapshot(model, batch, cut, carry)
        valid = batch.valid.clone()
        valid[:, :cut] = False
        if not bool(valid.any()):
            continue
        err = (resumed - ref_preds).abs().where(valid, torch.zeros_like(ref_preds))
        assert float(err.max().item()) <= cfg.snapshot_abs_tol


def test_snapshot_roundtrip_fingerprint(cfg, reference, model, tmp_path):
    batch = reference["batch"]
    run = windowed_forward(model, batch, [32, batch.max_steps], snapshots=True)
    snapshot = take_snapshot(model, batch, 32, run.snapshots[32])
    path = str(tmp_path / "snap.pt")
    save_snapshot(snapshot, path)
    reloaded = load_snapshot(path)
    assert snapshots_elementwise_stable(snapshot, reloaded)
