from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import torch

from .config import TrainConfig


@dataclass
class PlannedMicrobatch:
    microbatch_id: str
    global_index: int
    steps: list[dict[str, Any]]


@dataclass
class PlannedWindow:
    window_id: int
    microbatches: list[dict[str, Any]]


def plan_microbatches(admitted_steps: list[dict[str, Any]], microbatch_size: int) -> list[PlannedMicrobatch]:
    batches: list[PlannedMicrobatch] = []
    for start in range(0, len(admitted_steps), microbatch_size):
        slice_steps = admitted_steps[start : start + microbatch_size]
        index = len(batches)
        batches.append(
            PlannedMicrobatch(
                microbatch_id=f"MB-{index:04d}",
                global_index=index,
                steps=slice_steps,
            )
        )
    return batches


def plan_windows(admitted_steps: list[dict[str, Any]], config: TrainConfig) -> list[PlannedWindow]:
    microbatches = plan_microbatches(admitted_steps, config.microbatch_size)
    windows: list[PlannedWindow] = []
    for window_start in range(0, len(microbatches), config.window_microbatches):
        window_batches = microbatches[window_start : window_start + config.window_microbatches]
        window_id = window_start // config.window_microbatches
        planned_rows: list[dict[str, Any]] = []
        for local_index, batch in enumerate(window_batches):
            planned_rows.append(
                {
                    "microbatch_id": batch.microbatch_id,
                    "global_mb_index": batch.global_index,
                    "local_mb_index": local_index,
                    "window_id": window_id,
                    "assigned_worker": local_index % max(1, config.worker_count),
                    "steps": batch.steps,
                }
            )
        windows.append(PlannedWindow(window_id=window_id, microbatches=planned_rows))
    return windows


def boundary_flags(admitted_steps: list[dict[str, Any]], config: TrainConfig) -> dict[str, Any]:
    count = len(admitted_steps)
    all_single_fragment = count > 0 and all(len(step.get("fragments", [])) == 1 for step in admitted_steps)
    all_padding = count > 0 and all(int(step.get("valid_position_count", 0)) == 0 for step in admitted_steps)
    fewer_than_microbatch = 0 < count < config.microbatch_size
    single_step = count == 1
    all_fragment_lengths_equal = False
    if count:
        lengths = [fragment["length"] for step in admitted_steps for fragment in step.get("fragments", [])]
        all_fragment_lengths_equal = bool(lengths) and all(length == lengths[0] for length in lengths)
    partial_tail = count % config.microbatch_size != 0
    flags = {
        "single_parameter_fragment": all_single_fragment,
        "all_positions_padding": all_padding,
        "step_count_lt_microbatch": fewer_than_microbatch,
        "all_fragments_equal_length": all_fragment_lengths_equal,
        "single_step": single_step,
        "partial_microbatch_tail": partial_tail,
    }
    contains_single_fragment_step = any(len(step.get("fragments", [])) == 1 for step in admitted_steps)
    contains_all_padding_step = any(int(step.get("valid_position_count", 0)) == 0 for step in admitted_steps)
    contains_short_fragment_step = any(
        "short_fragment" in step.get("profile_tags", [])
        or any(fragment.get("is_short") or int(fragment.get("length", 0)) <= 2 for fragment in step.get("fragments", []))
        for step in admitted_steps
    )
    contains_equal_length_step = any(
        len(step.get("fragments", [])) > 1
        and all(fragment["length"] == step["fragments"][0]["length"] for fragment in step["fragments"])
        for step in admitted_steps
    )
    boundary_presence = {
        "contains_single_fragment_step": contains_single_fragment_step,
        "contains_all_padding_step": contains_all_padding_step,
        "contains_short_fragment_step": contains_short_fragment_step,
        "contains_equal_fragment_length_step": contains_equal_length_step,
    }
    flags.update(boundary_presence)
    flags["boundary_config_detected"] = any(
        flags[key]
        for key in (
            "single_parameter_fragment",
            "all_positions_padding",
            "step_count_lt_microbatch",
            "all_fragments_equal_length",
            "single_step",
            "contains_single_fragment_step",
            "contains_all_padding_step",
            "contains_short_fragment_step",
            "contains_equal_fragment_length_step",
        )
    )
    return flags


def tensorize_batch(steps: list[dict[str, Any]]) -> dict[str, torch.Tensor]:
    seq_len = int(steps[0]["seq_len"])
    feature_dim = int(steps[0].get("feature_dim", 4))
    batch_size = len(steps)
    features = torch.zeros((batch_size, seq_len, feature_dim), dtype=torch.float32)
    mask = torch.zeros((batch_size, seq_len), dtype=torch.float32)
    weights = torch.zeros((batch_size, seq_len), dtype=torch.float32)
    position_labels = torch.zeros((batch_size, seq_len), dtype=torch.float32)
    step_labels = torch.zeros((batch_size,), dtype=torch.float32)

    for row, step in enumerate(steps):
        step_features = step["features"]
        for position in range(seq_len):
            features[row, position, :] = torch.tensor(step_features[position][:feature_dim], dtype=torch.float32)
            mask[row, position] = float(step["mask"][position])
            weights[row, position] = float(step["position_weights"][position])
            position_labels[row, position] = float(step["position_labels"][position])
        step_labels[row] = float(step["step_label"])

    return {
        "features": features,
        "mask": mask,
        "weights": weights,
        "position_labels": position_labels,
        "step_labels": step_labels,
    }


def masked_position_statistics(
    position_logits: torch.Tensor,
    batch_tensors: dict[str, torch.Tensor],
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    probabilities = torch.sigmoid(position_logits)
    valid_weight = batch_tensors["weights"] * batch_tensors["mask"]
    numerator = (probabilities * valid_weight).sum(dim=1)
    denominator = valid_weight.sum(dim=1)
    judgment = numerator / denominator.clamp_min(1.0)
    return probabilities, numerator, denominator


def weighted_label_statistics(
    position_labels: torch.Tensor,
    batch_tensors: dict[str, torch.Tensor],
) -> tuple[torch.Tensor, torch.Tensor]:
    valid_weight = batch_tensors["weights"] * batch_tensors["mask"]
    numerator = (position_labels * valid_weight).sum(dim=1)
    denominator = valid_weight.sum(dim=1)
    return numerator, denominator
