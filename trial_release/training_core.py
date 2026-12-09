from __future__ import annotations

import hashlib
from typing import Any

import torch
import torch.nn.functional as F

from .model import TrialStepSequenceModel, shared_parameter_names
from .planning import masked_position_statistics, tensorize_batch, weighted_label_statistics


def digest_gradients(gradients: dict[str, torch.Tensor], ordered_names: list[str]) -> str:
    digest = hashlib.sha256()
    for name in ordered_names:
        tensor = gradients[name].detach().cpu().contiguous().view(-1).to(torch.float32)
        digest.update(name.encode("utf-8"))
        digest.update(tensor.numpy().tobytes())
    return digest.hexdigest()


def accumulate_gradients(
    contributions: list[dict[str, torch.Tensor]],
    ordered_names: list[str],
) -> dict[str, torch.Tensor]:
    if not contributions:
        raise ValueError("cannot accumulate an empty window")
    accumulator = {
        name: torch.zeros_like(contributions[0][name], dtype=torch.float32)
        for name in ordered_names
    }
    for contribution in contributions:
        for name in ordered_names:
            accumulator[name] = accumulator[name] + contribution[name].detach().cpu()
    return accumulator


def execute_microbatch(
    model: TrialStepSequenceModel,
    steps: list[dict[str, Any]],
    *,
    window_id: int,
    microbatch_id: str,
    global_mb_index: int,
    local_mb_index: int,
    worker_rank: int,
    param_version: int,
    collect_path_account: bool = True,
) -> dict[str, Any]:
    batch = tensorize_batch(steps)
    model.train()
    model.zero_grad(set_to_none=True)

    position_logits, step_logit = model(batch["features"], batch["mask"])
    valid_weight = batch["weights"] * batch["mask"]
    position_loss = F.binary_cross_entropy_with_logits(
        position_logits,
        batch["position_labels"],
        weight=valid_weight,
        reduction="sum",
    ) / valid_weight.sum().clamp_min(1.0)
    step_loss = F.binary_cross_entropy_with_logits(step_logit, batch["step_labels"], reduction="mean")
    loss = position_loss + 0.5 * step_loss
    loss.backward()

    ordered_names = [name for name, _ in model.named_parameters()]
    gradients = {
        name: parameter.grad.detach().clone()
        for name, parameter in model.named_parameters()
        if parameter.grad is not None
    }
    missing = set(ordered_names) - set(gradients)
    if missing:
        raise RuntimeError(f"missing gradients for parameters: {sorted(missing)}")

    probabilities, weighted_numerator, weighted_denominator = masked_position_statistics(position_logits, batch)
    label_numerator, _ = weighted_label_statistics(batch["position_labels"], batch)
    predicted_binary = (probabilities >= 0.5).to(torch.float32)
    correct_weight = ((predicted_binary == batch["position_labels"]).to(torch.float32) * valid_weight).sum(dim=1)

    shared_names = shared_parameter_names(model)
    shared_max = 0.0
    for name in shared_names:
        shared_max = max(shared_max, float(gradients[name].abs().max().item()))

    step_records: list[dict[str, Any]] = []
    for row, step in enumerate(steps):
        admission = step["admission"]
        denominator = float(weighted_denominator[row].item())
        label_denominator = denominator
        step_records.append(
            {
                "record_type": "step_prediction",
                "step_id": step["step_id"],
                "experiment_id": step["experiment_id"],
                "processing_seq": int(admission["processing_seq"]),
                "arrival_seq": int(admission["arrival_seq"]),
                "admission_event_id": admission["admission_event_id"],
                "delivery_token": admission["delivery_token"],
                "quota_token": admission["quota_token"],
                "retransmission_of": admission.get("retransmission_of"),
                "window_id": window_id,
                "microbatch_id": microbatch_id,
                "global_mb_index": global_mb_index,
                "local_mb_index": local_mb_index,
                "worker_rank": worker_rank,
                "param_version": param_version,
                "prediction_logit": float(step_logit[row].item()),
                "prediction_probability": float(torch.sigmoid(step_logit[row]).item()),
                "position_weighted_judgment": float((weighted_numerator[row] / weighted_denominator[row].clamp_min(1.0)).item()),
                "weighted_judgment": float(weighted_numerator[row].item() / denominator) if denominator > 0.0 else None,
                "weighted_numerator": float(weighted_numerator[row].item()),
                "weighted_denominator": denominator,
                "weighted_label_numerator": float(label_numerator[row].item()),
                "weighted_label": float(label_numerator[row].item() / label_denominator) if label_denominator > 0.0 else None,
                "weighted_correct_weight": float(correct_weight[row].item()),
                "valid_position_count": int(batch["mask"][row].sum().item()),
                "padding_position_count": int((1.0 - batch["mask"][row]).sum().item()),
                "position_logits": [float(value) for value in position_logits[row].detach().cpu().tolist()],
                "profile_tags": list(step.get("profile_tags", [])),
            }
        )

    path_account: dict[str, Any] | None = None
    if collect_path_account:
        path_account = {
            "record_type": "path_consumption",
            "window_id": window_id,
            "microbatch_id": microbatch_id,
            "path_id": microbatch_id,
            "global_mb_index": global_mb_index,
            "local_mb_index": local_mb_index,
            "worker_rank": worker_rank,
            "assigned_worker": worker_rank,
            "step_ids": [step["step_id"] for step in steps],
            "experiment_ids": sorted({step["experiment_id"] for step in steps}),
            "effective_step_count": len(steps),
            "valid_position_count": int(batch["mask"].sum().item()),
            "padding_position_count": int((1.0 - batch["mask"]).sum().item()),
            "virtual_duplicate_position_count": 0,
            "shared_parameter_count": len(shared_names),
            "gradient_digest": digest_gradients(gradients, ordered_names),
            "shared_gradient_max_abs": shared_max,
            "loss": float(loss.item()),
        }

    return {
        "gradients": gradients,
        "step_records": step_records,
        "path_account": path_account,
        "loss": float(loss.item()),
        "ordered_names": ordered_names,
        "shared_names": shared_names,
    }
