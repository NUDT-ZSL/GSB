from __future__ import annotations

import numpy as np

from skillrag.ce import (
    audit_ce,
    causality_probe,
    independent_token_losses,
    locate_ce_mismatch,
    masked_mean,
    pad_batch,
)
from skillrag.model import TinyCausalLM


def test_independent_ce_matches_manual_formula() -> None:
    rng = np.random.default_rng(0)
    logits = rng.normal(size=(2, 4, 5))
    labels = rng.integers(0, 5, size=(2, 4))
    losses, valid = independent_token_losses(logits, labels, pad_id=0)
    for b in range(2):
        for t in range(4):
            if not valid[b, t]:
                assert losses[b, t] == 0.0
                continue
            shifted = logits[b, t] - np.max(logits[b, t])
            expected = np.log(np.sum(np.exp(shifted))) - shifted[labels[b, t]]
            assert abs(losses[b, t] - expected) < 1e-12
    assert abs(masked_mean(losses, valid) - float(np.sum(losses * valid) / valid.sum())) < 1e-12


def test_pad_batch_right_shift_and_padding_mask() -> None:
    sequences = [[3, 4, 5, 6], [7, 8, 9, 10, 11, 12]]
    x, y, valid, _ = pad_batch(sequences, pad_id=0)
    assert x.shape == y.shape == valid.shape == (2, 5)
    assert x[0].tolist() == [3, 4, 5, 6, 0]
    assert y[0].tolist() == [4, 5, 6, 0, 0]
    assert valid[0].tolist() == [1, 1, 1, 0, 0]
    assert valid[1].sum() == 5


def test_mismatch_locator_reports_sample_and_position() -> None:
    training = np.zeros((2, 4))
    independent = np.zeros((2, 4))
    training[1, 2] = 0.4
    valid = np.ones((2, 4))
    labels = np.zeros((2, 4), dtype=int)
    found = locate_ce_mismatch(training, independent, valid, labels, [101, 202], 1e-6)
    assert found is not None
    assert found["sample_id"] == 202
    assert found["target_position"] == 2


def test_audit_ce_and_causality_probe() -> None:
    rng = np.random.default_rng(1)
    logits = rng.normal(size=(1, 5, 7))
    labels = np.array([[1, 2, 3, 4, 5]])
    valid = np.ones((1, 5))
    losses, _ = independent_token_losses(logits, labels, pad_id=0)
    loss = masked_mean(losses, valid)
    audit = audit_ce(
        logits,
        labels,
        valid,
        loss,
        [42],
        training_token_losses=losses,
        pad_id=0,
    )
    assert audit["passed"]
    assert audit["max_abs_diff"] < 1e-12

    model = TinyCausalLM(vocab_size=7, max_len=6, d_model=6, d_hidden=8, seed=2)
    probe = causality_probe(model, [1, 2, 3, 4, 5, 6])
    assert probe["passed"]
    assert probe["max_abs_diff"] == 0.0

    class Leaky:
        vocab_size = 7

        def logits(self, x: np.ndarray) -> np.ndarray:
            table = np.arange(7, dtype=float)[None, None, :]
            return table + np.sum(x, axis=1)[:, None, None]

    leak = causality_probe(Leaky(), [1, 2, 3, 4, 5, 6])
    assert not leak["passed"]


def test_model_gradients_match_finite_difference() -> None:
    model = TinyCausalLM(vocab_size=7, max_len=5, d_model=6, d_hidden=8, seed=11)
    x = np.array([[1, 2, 3, 4, 5]])
    y = np.array([[2, 3, 4, 5, 6]])
    valid = np.ones((1, 5))
    _, grads, _, _ = model.loss_and_grads(x, y, valid)
    for name, index in [("Wout", (0, 1)), ("E", (2, 2)), ("Wq", (1, 0)), ("g1", (0,))]:
        original = model.params[name][index]
        h = 1e-6
        model.params[name][index] = original + h
        plus, _, _, _ = model.loss_and_grads(x, y, valid)
        model.params[name][index] = original - h
        minus, _, _, _ = model.loss_and_grads(x, y, valid)
        model.params[name][index] = original
        numeric = (plus - minus) / (2 * h)
        assert abs(float(grads[name][index]) - numeric) < 2e-7
