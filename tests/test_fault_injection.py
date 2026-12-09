"""故障注入：证明审计能真正拦截重复计权、漏计与掩码泄漏，
而不是恒为通过。"""

import numpy as np

from aging_trainer.audit import audit_run
from aging_trainer.corpus import build_corpus
from aging_trainer.config import Config
from aging_trainer.reference import run_reference
from aging_trainer.trainer import run_microbatch_training


def _base():
    cfg = Config("fault", seed=13, n_pages=80, delivery="shuffle",
                 duplicate_fraction=0.2, bucket_scheme="wide")
    corpus = build_corpus(cfg)
    run = run_microbatch_training(corpus)
    ref = run_reference(corpus)
    return cfg, corpus, run, ref


def test_audit_catches_duplicate_weighting():
    cfg, corpus, run, ref = _base()
    # 注入：让一条重复投递被实际计权，并让唯一页被计两次。
    dup_entry = next(e for e in run.ledger if e.is_duplicate)
    dup_entry.applied_weight = 1.0
    verdict = audit_run(cfg, corpus, run, ref)
    weight_check = next(c for c in verdict.checks
                        if c.name == "weight_accounting")
    assert weight_check.passed is False
    assert verdict.deliverable is False


def test_audit_catches_never_counted_page():
    cfg, corpus, run, ref = _base()
    run.never_counted_page_ids.append(42)
    verdict = audit_run(cfg, corpus, run, ref)
    weight_check = next(c for c in verdict.checks
                        if c.name == "weight_accounting")
    numeric_check = next(c for c in verdict.checks
                         if c.name == "numeric_safety")
    assert weight_check.passed is False
    assert numeric_check.passed is False
    assert verdict.deliverable is False


def test_audit_catches_padding_mask_leak():
    cfg, corpus, run, ref = _base()
    # 注入：把若干高补齐页的微批次损失污染为偏大值，模拟补齐行进损失。
    high = corpus.high_padding_pages()
    for page_index in high[:5]:
        run.page_losses[page_index] *= 1.001  # 约 1e-3，超过 1e-4 界限
    verdict = audit_run(cfg, corpus, run, ref)
    loss_check = next(c for c in verdict.checks
                      if c.name == "masked_page_loss")
    assert loss_check.passed is False
    assert verdict.max_page_loss_rel > 1e-4
    assert verdict.deliverable is False


def test_audit_catches_parameter_trajectory_drift():
    cfg, corpus, run, ref = _base()
    run.step_snapshots = run.step_snapshots.copy()
    run.step_snapshots[2] += 1e-3
    verdict = audit_run(cfg, corpus, run, ref)
    traj_check = next(c for c in verdict.checks
                      if c.name == "parameter_trajectory")
    assert traj_check.passed is False
    assert verdict.first_offending_step == 2
    assert verdict.deliverable is False


def test_audit_catches_nan_and_negative_loss():
    cfg, corpus, run, ref = _base()
    run.page_losses[0] = np.nan
    verdict_nan = audit_run(cfg, corpus, run, ref)
    assert verdict_nan.has_nan is True
    assert verdict_nan.deliverable is False

    run.page_losses[0] = -1.0
    verdict_neg = audit_run(cfg, corpus, run, ref)
    assert verdict_neg.has_negative_loss is True
    assert verdict_neg.deliverable is False


def test_audit_catches_dropped_high_padding_pages():
    cfg, corpus, run, ref = _base()
    high = corpus.high_padding_pages()
    run.dropped_page_ids = list(map(int, high[:3]))
    verdict = audit_run(cfg, corpus, run, ref)
    loss_check = next(c for c in verdict.checks
                      if c.name == "masked_page_loss")
    drop_frac = len(run.dropped_page_ids) / corpus.n_pages
    assert drop_frac > 0.01
    assert loss_check.passed is False
    assert verdict.deliverable is False
