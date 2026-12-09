import itertools

import numpy as np
from aging_trainer.config import BUCKETS, MICROBATCH_SIZES, ACCUM_WINDOWS
from aging_trainer.audit import audit_run
from aging_trainer.corpus import build_corpus
from aging_trainer.config import Config
from aging_trainer.reference import run_reference
from aging_trainer.trainer import run_microbatch_training

DELIVERIES = ["in_order", "shuffle", "block_shuffle", "duplicate_heavy"]


def _evaluate(cfg):
    corpus = build_corpus(cfg)
    run = run_microbatch_training(corpus)
    ref = run_reference(corpus)
    verdict = audit_run(cfg, corpus, run, ref)
    return corpus, run, ref, verdict


def test_full_grid_matches_reference():
    # 3 桶宽 x 3 微批次 x 3 累积窗口 x 4 投递方案的代表性全组合
    for scheme, mb, aw, delivery in itertools.product(
        list(BUCKETS), MICROBATCH_SIZES, ACCUM_WINDOWS, DELIVERIES
    ):
        cfg = Config(
            f"g-{scheme}-{mb}-{aw}-{delivery}", seed=19, n_pages=120,
            bucket_scheme=scheme, microbatch_size=mb, accum_pages=aw,
            delivery=delivery, duplicate_fraction=0.15,
        )
        _, run, ref, verdict = _evaluate(cfg)
        assert np.array_equal(run.window_of_page, ref.window_of_page)
        assert run.n_steps == cfg.expected_steps
        assert verdict.max_page_loss_rel <= 1e-4
        assert verdict.max_param_abs <= 1e-6
        assert verdict.first_offending_step is None
        assert verdict.batch_loss_rel <= 0.002
        assert not verdict.duplicate_page_ids == [] or delivery in (
            "in_order",
        ) or cfg.duplicate_fraction == 0
        assert verdict.never_counted_page_ids == []
        assert verdict.deliverable is True


def test_weight_window_recomputable_per_page():
    cfg = Config("recomp", seed=3, n_pages=80, delivery="shuffle",
                 duplicate_fraction=0.2, accum_pages=12)
    corpus, run, _, _ = _evaluate(cfg)
    unique = [e for e in run.ledger if not e.is_duplicate]
    assert len(unique) == corpus.n_pages
    for entry in unique:
        assert entry.window_index == corpus.canonical_window_of(
            entry.page_id, cfg.accum_pages
        )
        assert entry.applied_weight == entry.declared_weight == 1.0
    dup = [e for e in run.ledger if e.is_duplicate]
    assert all(e.applied_weight == 0.0 for e in dup)
    applied = sum(e.applied_weight for e in run.ledger)
    assert applied == float(corpus.n_pages)


def test_masked_loss_independent_of_padding_values():
    cfg = Config("mask", seed=8, n_pages=60, bucket_scheme="wide",
                 high_padding_fraction=0.9)
    corpus, run, ref, verdict = _evaluate(cfg)
    assert verdict.high_padding_fraction >= 0.5
    assert verdict.max_page_loss_rel <= 1e-4
    assert verdict.deliverable is True


def test_step_count_gap_at_most_one_and_no_dropped_pages():
    cfg = Config("steps", seed=5, n_pages=37, microbatch_size=8,
                 accum_pages=10, delivery="block_shuffle")
    _, run, _, verdict = _evaluate(cfg)
    assert abs(run.n_steps - cfg.expected_steps) <= 1
    assert run.dropped_page_ids == []
    assert run.n_steps == cfg.expected_steps
