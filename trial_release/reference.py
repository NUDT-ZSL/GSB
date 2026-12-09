from __future__ import annotations

from pathlib import Path
from typing import Any

import torch

from .accounts import (
    build_consumer_account,
    build_parameter_reduction_rows,
    build_window_summary,
)
from .artifacts import write_run_artifacts
from .config import TrainConfig
from .model import build_model, shared_parameter_names, set_cpu_deterministic_threads
from .planning import boundary_flags, plan_windows
from .runner_common import Timer, apply_optimizer_commit, build_run_manifest
from .stats import aggregate_weighted_stats
from .stream import load_corpus
from .training_core import accumulate_gradients, execute_microbatch


def run_reference_training(
    corpus_dir: str | Path,
    config: TrainConfig | None = None,
    out_dir: str | Path | None = None,
) -> dict[str, Any]:
    set_cpu_deterministic_threads()
    config = config or TrainConfig(mode="reference")
    config = TrainConfig(**{**config.as_dict(), "mode": "reference"})
    resolved = load_corpus(corpus_dir)
    windows = plan_windows(resolved["admitted"], config)
    boundary = boundary_flags(resolved["admitted"], config)

    model = build_model(config.seed, config.feature_dim, config.hidden_dim)
    optimizer = torch.optim.SGD(model.parameters(), lr=config.learning_rate)
    ordered_names = [name for name, _ in model.named_parameters()]
    shared_names = shared_parameter_names(model)

    step_outputs: list[dict[str, Any]] = []
    gradient_ledger: list[dict[str, Any]] = []
    commit_ledger: list[dict[str, Any]] = []
    window_gradients: list[dict[str, Any]] = []
    param_version = 0
    commit_sequence = 0
    timer = Timer()

    for window in windows:
        window_id = window.window_id
        batches = window.microbatches
        executions: list[tuple[dict[str, Any], dict[str, Any]]] = []

        for batch in batches:
            execution = execute_microbatch(
                model,
                batch["steps"],
                window_id=window_id,
                microbatch_id=batch["microbatch_id"],
                global_mb_index=batch["global_mb_index"],
                local_mb_index=batch["local_mb_index"],
                worker_rank=batch["assigned_worker"],
                param_version=param_version,
            )
            executions.append((batch, execution))
            step_outputs.extend(execution["step_records"])
            gradient_ledger.append(execution["path_account"])

        ordered_executions = sorted(executions, key=lambda item: item[0]["global_mb_index"])
        window_grad = accumulate_gradients(
            [execution["gradients"] for _, execution in ordered_executions],
            ordered_names,
        )
        window_gradients.append({"window_id": window_id, "gradients": window_grad})

        consumer_accounts: list[dict[str, Any]] = []
        for rank in range(config.worker_count):
            rank_items = [(batch, execution) for batch, execution in executions if batch["assigned_worker"] == rank]
            path_records = [execution["path_account"] for _, execution in rank_items]
            contributions = [{"gradients": execution["gradients"]} for _, execution in rank_items]
            account = build_consumer_account(
                window_id=window_id,
                worker_rank=rank,
                path_records=path_records,
                contributions=contributions,
                ordered_names=ordered_names,
            )
            consumer_accounts.append(account)
            gradient_ledger.append(account)

        gradient_ledger.extend(
            build_parameter_reduction_rows(
                window_id=window_id,
                window_gradients=window_grad,
                ordered_names=ordered_names,
                shared_names=shared_names,
                path_count=len(batches),
            )
        )
        summary = build_window_summary(
            window_id=window_id,
            window_microbatches=batches,
            path_records=[execution["path_account"] for _, execution in executions],
            consumer_accounts=consumer_accounts,
            window_gradients=window_grad,
            ordered_names=ordered_names,
            shared_names=shared_names,
            total_windows=len(windows),
            microbatch_size=config.microbatch_size,
            configured_window_microbatches=config.window_microbatches,
        )
        summary["final_window"] = window_id == len(windows) - 1
        gradient_ledger.append(summary)

        commit_sequence += 1
        commit_row, param_version = apply_optimizer_commit(
            model=model,
            optimizer=optimizer,
            window={"microbatches": batches},
            window_id=window_id,
            window_gradients=window_grad,
            commit_sequence=commit_sequence,
            version_before=param_version,
            committed_by="single_process_sequential_reference",
            microbatch_size=config.microbatch_size,
        )
        commit_row["final_window"] = window_id == len(windows) - 1
        commit_ledger.append(commit_row)

    elapsed = timer.elapsed()
    step_outputs.sort(key=lambda row: (row["processing_seq"], row["step_id"]))
    stats = aggregate_weighted_stats(step_outputs)
    manifest = build_run_manifest(
        mode="reference",
        config=config,
        resolved=resolved,
        boundary=boundary,
        window_count=len(windows),
        microbatch_count=sum(len(window.microbatches) for window in windows),
    )
    result: dict[str, Any] = {
        "mode": "reference",
        "config": config.as_dict(),
        "manifest": manifest,
        "boundary": boundary,
        "step_outputs": step_outputs,
        "gradient_ledger": gradient_ledger,
        "commit_ledger": commit_ledger,
        "stats": stats,
        "resolved": resolved,
        "window_gradients": window_gradients,
        "runtime": {"timing": {"train_wall_seconds": elapsed, "mode": "reference"}},
        "fault": {"name": "none"},
    }
    if out_dir is not None:
        write_run_artifacts(out_dir, result)
    return result
