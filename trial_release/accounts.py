from __future__ import annotations

from typing import Any

import torch

from .model import parameter_digest
from .training_core import accumulate_gradients, digest_gradients


def build_consumer_account(
    *,
    window_id: int,
    worker_rank: int,
    path_records: list[dict[str, Any]],
    contributions: list[dict[str, Any]],
    ordered_names: list[str],
) -> dict[str, Any]:
    if contributions:
        partial = accumulate_gradients(
            [item["gradients"] for item in contributions],
            ordered_names,
        )
        digest = digest_gradients(partial, ordered_names)
        max_abs = max(float(partial[name].abs().max().item()) for name in ordered_names)
    else:
        digest = None
        max_abs = 0.0
    return {
        "record_type": "consumer_reduction",
        "window_id": window_id,
        "worker_rank": worker_rank,
        "process_id": f"worker-{worker_rank}",
        "path_count": len(path_records),
        "path_ids": [row["microbatch_id"] for row in path_records],
        "reduction_parameter_count": len(ordered_names),
        "partial_gradient_digest": digest,
        "partial_gradient_max_abs": max_abs,
        "zero_contribution": len(path_records) == 0 or all(row["shared_gradient_max_abs"] == 0.0 for row in path_records),
    }


def build_parameter_reduction_rows(
    *,
    window_id: int,
    window_gradients: dict[str, torch.Tensor],
    ordered_names: list[str],
    shared_names: list[str],
    path_count: int,
) -> list[dict[str, Any]]:
    shared_set = set(shared_names)
    rows: list[dict[str, Any]] = []
    for name in ordered_names:
        gradient = window_gradients[name]
        rows.append(
            {
                "record_type": "parameter_reduction",
                "window_id": window_id,
                "parameter_name": name,
                "parameter_role": "shared_submodule" if name in shared_set else "model_parameter",
                "consumption_path_count": path_count,
                "reduction_order": "global_microbatch_index",
                "gradient_max_abs": float(gradient.abs().max().item()),
                "gradient_digest": parameter_digest(gradient),
            }
        )
    return rows


def build_window_summary(
    *,
    window_id: int,
    window_microbatches: list[dict[str, Any]],
    path_records: list[dict[str, Any]],
    consumer_accounts: list[dict[str, Any]],
    window_gradients: dict[str, torch.Tensor],
    ordered_names: list[str],
    shared_names: list[str],
    total_windows: int,
    microbatch_size: int,
    configured_window_microbatches: int,
) -> dict[str, Any]:
    last_batch = window_microbatches[-1]
    tail_step_count = len(last_batch["steps"])
    valid_positions = sum(int(row["valid_position_count"]) for row in path_records)
    padding_positions = sum(int(row["padding_position_count"]) for row in path_records)
    shared_max = 0.0
    for name in shared_names:
        shared_max = max(shared_max, float(window_gradients[name].abs().max().item()))
    return {
        "record_type": "window_reduction_account",
        "reduction_id": f"RED-W{window_id:03d}-WINDOW",
        "window_id": window_id,
        "total_windows": total_windows,
        "consumption_path_count": len(window_microbatches),
        "path_ids": [batch["microbatch_id"] for batch in window_microbatches],
        "consumer_count": len(consumer_accounts),
        "consumer_path_counts": {
            str(account["worker_rank"]): int(account["path_count"]) for account in consumer_accounts
        },
        "reduction_count": len(ordered_names),
        "shared_reduction_count": len(shared_names),
        "fold_add_count": len(window_microbatches) * len(ordered_names),
        "effective_step_count": sum(len(batch["steps"]) for batch in window_microbatches),
        "valid_position_count": valid_positions,
        "padding_position_count": padding_positions,
        "virtual_duplicate_position_count": 0,
        "tail_microbatch_step_count": tail_step_count,
        "partial_microbatch_tail": tail_step_count < microbatch_size,
        "window_microbatch_count": len(window_microbatches),
        "partial_window_tail": len(window_microbatches) < configured_window_microbatches,
        "final_window": window_id == total_windows - 1,
        "gradient_digest": digest_gradients(window_gradients, ordered_names),
        "shared_gradient_max_abs": shared_max,
    }
