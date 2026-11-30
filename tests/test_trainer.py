from __future__ import annotations

import pytest
import torch

from sft_conflict.errors import NonFiniteLossError


def test_training_records_conflict_weights_and_validation(trainer_factory):
    trainer = trainer_factory(uniform=False)
    results = trainer.fit(validation_every=2)
    assert len(results["round_logs"]) == 4
    first = results["round_logs"][0]
    assert set(first["conflict"]["task_names"]) == set(trainer.task_names)
    assert len(first["conflict"]["conflict_matrix"]) == 3
    for log in results["round_logs"]:
        assert abs(sum(log["post_update_weights"].values()) - 1.0) < 1e-6
        assert all(norm > 0 for norm in log["gradient_norms"].values())
    assert "general_qa" in results["final_validation"]
    assert results["warmstart_logs"]


def test_dynamic_and_uniform_diverge_in_weight_history(trainer_factory):
    dynamic = trainer_factory(uniform=False).fit(validation_every=4)
    uniform = trainer_factory(uniform=True).fit(validation_every=4)
    dynamic_weights = [
        list(log["post_update_weights"].values()) for log in dynamic["round_logs"]
    ]
    uniform_weights = [
        list(log["post_update_weights"].values()) for log in uniform["round_logs"]
    ]
    assert all(len(set(round(v, 6) for v in row)) == 1 for row in uniform_weights)
    assert any(
        max(row) - min(row) > 1e-4 for row in dynamic_weights
    )


def test_non_finite_loss_is_intercepted(trainer_factory, monkeypatch):
    trainer = trainer_factory()

    def broken_criterion(_logits, _targets):
        return torch.tensor(float("inf"), requires_grad=True)

    monkeypatch.setattr(trainer, "criterion", broken_criterion)
    with pytest.raises(NonFiniteLossError) as exc:
        trainer.run_round(1)
    assert exc.value.error_code == "E_NON_FINITE_LOSS"


def test_gradient_vectors_are_finite_and_recorded(trainer_factory):
    trainer = trainer_factory()
    log = trainer.run_round(1)
    for vector in log["conflict"]["gradient_vectors"]:
        assert all(isinstance(value, float) for value in vector)
        assert all(value == value and abs(value) != float("inf") for value in vector)
