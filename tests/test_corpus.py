import numpy as np
import pytest

from aging_trainer.config import Config
from aging_trainer.corpus import build_corpus


def test_corpus_deterministic_and_rebuildable():
    cfg = Config("det", seed=123, n_pages=200)
    first = build_corpus(cfg)
    second = build_corpus(cfg)
    assert first.fingerprint() == second.fingerprint()
    for attr in ("page_ids", "labels", "offsets", "features", "lengths"):
        assert np.array_equal(
            getattr(first.pages, attr), getattr(second.pages, attr)
        )


def test_corpus_fields_present():
    cfg = Config("fields", seed=1, n_pages=20)
    corpus = build_corpus(cfg)
    assert corpus.pages.page_ids.shape == (20,)
    assert set(np.unique(corpus.pages.labels)).issubset(set(range(4)))
    assert corpus.pages.features.shape[1] == 8
    assert corpus.first_seen.shape == (20,)
    assert (corpus.first_seen >= 0).all()


@pytest.mark.parametrize("scheme", ["narrow", "medium", "wide"])
def test_bucket_three_tiers_and_padding(scheme):
    cfg = Config("b", seed=4, n_pages=300, bucket_scheme=scheme)
    corpus = build_corpus(cfg)
    assert len(corpus.config.bucket_upper) >= 3
    for index in range(corpus.n_pages):
        assert corpus.padded_length_of(index) >= corpus.pages.page_length(index)
        assert 0.0 < corpus.valid_ratio_of(index) <= 1.0


def test_high_padding_fraction_reaches_half():
    cfg = Config("hp", seed=9, n_pages=2000, bucket_scheme="wide")
    corpus = build_corpus(cfg)
    assert len(corpus.high_padding_pages()) / corpus.n_pages == pytest.approx(
        0.5, abs=0.01
    )


def test_all_high_padding_short_pages():
    cfg = Config(
        "ahp", seed=9, n_pages=100, bucket_scheme="wide",
        short_page_fraction=0.0, high_padding_fraction=1.0,
    )
    corpus = build_corpus(cfg)
    assert len(corpus.high_padding_pages()) == corpus.n_pages
    assert cfg.edge_flags()["all_high_padding"] is True


@pytest.mark.parametrize("delivery", ["in_order", "shuffle", "block_shuffle",
                                      "duplicate_heavy"])
def test_delivery_duplicates_have_zero_declared_weight(delivery):
    cfg = Config(
        "d", seed=7, n_pages=100, delivery=delivery, duplicate_fraction=0.2,
    )
    corpus = build_corpus(cfg)
    assert corpus.delivery_weight.sum() == 100.0
    assert set(np.unique(corpus.delivery_weight)).issubset({0.0, 1.0})
    if delivery == "duplicate_heavy":
        assert len(corpus.deliveries) > 100


def test_empty_corpus():
    corpus = build_corpus(Config("e", seed=2, n_pages=0))
    assert corpus.n_pages == 0
    assert corpus.deliveries.shape == (0,)
    assert corpus.high_padding_pages().shape == (0,)
    assert isinstance(corpus.fingerprint(), int)
