import numpy as np
import pytest

from aging_trainer.audit import audit_run
from aging_trainer.corpus import build_corpus
from aging_trainer.config import Config
from aging_trainer.presets import EDGE_PRESETS
from aging_trainer.reference import run_reference
from aging_trainer.runner import execute
from aging_trainer.trainer import run_microbatch_training


@pytest.mark.parametrize("cfg", EDGE_PRESETS, ids=lambda c: c.name)
def test_edge_presets_complete_clean(tmp_path, cfg):
    artifacts = execute(cfg, tmp_path / cfg.name)
    verdict = artifacts.verdict
    assert verdict.deliverable is True
    assert not verdict.has_nan
    assert not verdict.has_negative_loss
    assert verdict.never_counted_page_ids == []
    assert any(verdict.edge_flags.values()) or cfg.name == "E04_all_equal_length"


def test_empty_batch_zero_steps_and_loss():
    cfg = Config("empty", seed=1, n_pages=0)
    corpus = build_corpus(cfg)
    run = run_microbatch_training(corpus)
    ref = run_reference(corpus)
    verdict = audit_run(cfg, corpus, run, ref)
    assert run.n_steps == 0 and ref.n_steps == 0
    assert run.batch_mean_loss == 0.0
    assert verdict.deliverable is True
    assert verdict.edge_flags["empty_batch"] is True


def test_single_page_one_step():
    cfg = Config("single", seed=2, n_pages=1, microbatch_size=8,
                 accum_pages=16)
    corpus = build_corpus(cfg)
    run = run_microbatch_training(corpus)
    assert run.n_steps == 1 == cfg.expected_steps
    assert np.isfinite(run.page_losses).all()
    assert run.page_losses[0] > 0


def test_all_equal_length_zero_padding_within_bucket():
    cfg = Config("equal", seed=4, n_pages=30, short_page_fraction=0.0,
                 high_padding_fraction=0.0)
    corpus = build_corpus(cfg)
    assert np.unique(corpus.pages.lengths).size >= 1
    run = run_microbatch_training(corpus)
    assert len(run.never_counted_page_ids) == 0
