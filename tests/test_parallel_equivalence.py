from __future__ import annotations

import json

import torch

from ecological_lm.batches import CorpusStore, build_update_batches, load_training_schedule
from ecological_lm.compare import relative_error
from ecological_lm.model import (
    TransformerConfig,
    build_model,
    load_full_state_into_model,
    masked_lm_loss,
)
from ecological_lm.reference import gradient_norm, reference_loss_and_gradients
from ecological_lm.tensor_parallel import run_tensor_parallel_probe
from ecological_lm.trainer import probe_local_parallel_gradients


def _first_batch(experiment):
    schedule = load_training_schedule(experiment["data_dir"])
    corpus = CorpusStore.load(experiment["data_dir"])
    return build_update_batches(
        schedule["updates"][0],
        corpus,
        experiment["tokenizer"],
        experiment["model_config"]["training"]["mask_probability"],
    )


def _reference(experiment):
    batch = _first_batch(experiment)
    config = TransformerConfig.from_dict(experiment["model_config"]["architecture"])
    return reference_loss_and_gradients(
        experiment["initial"]["state_dict"],
        batch["input_ids"],
        batch["labels"],
        config,
    )


def test_reference_matches_transformer(experiment):
    batch = _first_batch(experiment)
    config = TransformerConfig.from_dict(experiment["model_config"]["architecture"])
    model = build_model(config)
    load_full_state_into_model(model, experiment["initial"]["state_dict"])
    logits = model(batch["input_ids"])
    active = int(batch["labels"].ne(-100).sum())
    loss = masked_lm_loss(logits, batch["labels"], reduction="sum") / active
    expected_loss, expected_gradients, expected_norm, _ = _reference(experiment)
    assert abs(float(loss.detach()) - expected_loss) < 1e-6
    gradients = torch.autograd.grad(loss, tuple(model.parameters()))
    actual_norm = gradient_norm(
        {
            name: gradient.detach()
            for name, gradient in zip(experiment["initial"]["state_dict"], gradients)
        }
    )
    assert abs(actual_norm - expected_norm) < 1e-6


def test_data_parallel_and_gradient_accumulation_match_reference(experiment):
    plans_file = json.loads((experiment["data_dir"] / "configs" / "parallel_plans.json").read_text())
    expected_loss, _, expected_norm, _ = _reference(experiment)
    for plan_name in ("grad_accum", "data_parallel", "dp_accum"):
        measured = probe_local_parallel_gradients(
            experiment["data_dir"],
            experiment["initial"],
            plans_file["plans"][plan_name],
            experiment["seed"],
            probe_updates=1,
        )[0]
        assert relative_error(measured["loss"], expected_loss) < 1e-5
        assert relative_error(measured["gradient_norm"], expected_norm) < 1e-5


def test_tensor_parallel_gradient_assembles_to_baseline(experiment):
    plans_file = json.loads((experiment["data_dir"] / "configs" / "parallel_plans.json").read_text())
    expected_loss, _, expected_norm, _ = _reference(experiment)
    probe = run_tensor_parallel_probe(
        experiment["data_dir"],
        experiment["artifact_dir"],
        experiment["initial"],
        plans_file["plans"]["tensor_parallel"],
        experiment["seed"],
        probe_updates=1,
    )
    row = probe["steps"][0]
    assert probe["loopback"]["available_after_release"] is True
    assert relative_error(row["loss_rank0"], expected_loss) < 1e-5
    assert relative_error(row["gradient_norm_assembled"], expected_norm) < 2e-5
