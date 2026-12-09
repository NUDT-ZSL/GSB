from __future__ import annotations

import multiprocessing as mp
import os
from pathlib import Path
from typing import Any

import torch

from .accounts import (
    build_consumer_account,
    build_parameter_reduction_rows,
    build_window_summary,
)
from .artifacts import write_run_artifacts
from .config import FaultSpec, TrainConfig
from .model import build_model, shared_parameter_names, set_cpu_deterministic_threads
from .planning import boundary_flags, plan_windows
from .runner_common import Timer, apply_optimizer_commit, build_run_manifest
from .stats import aggregate_weighted_stats
from .stream import load_corpus
from .training_core import accumulate_gradients, execute_microbatch


_WORKER_MODEL: torch.nn.Module | None = None
_WORKER_NAMES: list[str] = []
_WORKER_CONFIG: TrainConfig | None = None


def _worker_init(config_dict: dict[str, Any]) -> None:
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    set_cpu_deterministic_threads()
    global _WORKER_MODEL, _WORKER_NAMES, _WORKER_CONFIG
    _WORKER_CONFIG = TrainConfig(**config_dict)
    _WORKER_MODEL = build_model(_WORKER_CONFIG.seed, _WORKER_CONFIG.feature_dim, _WORKER_CONFIG.hidden_dim)
    _WORKER_NAMES = [name for name, _ in _WORKER_MODEL.named_parameters()]


def _worker_run_window(task: dict[str, Any]) -> dict[str, Any]:
    if _WORKER_MODEL is None or _WORKER_CONFIG is None:
        raise RuntimeError("worker model was not initialized")
    set_cpu_deterministic_threads()
    _WORKER_MODEL.load_state_dict(task["state_dict"])

    path_records: list[dict[str, Any]] = []
    step_records: list[dict[str, Any]] = []
    contributions: list[dict[str, Any]] = []

    for batch in task["microbatches"]:
        execution = execute_microbatch(
            _WORKER_MODEL,
            batch["steps"],
            window_id=task["window_id"],
            microbatch_id=batch["microbatch_id"],
            global_mb_index=batch["global_mb_index"],
            local_mb_index=batch["local_mb_index"],
            worker_rank=task["worker_rank"],
            param_version=task["param_version"],
        )
        path_records.append(execution["path_account"])
        step_records.extend(execution["step_records"])
        contributions.append(
            {
                "microbatch_id": batch["microbatch_id"],
                "global_mb_index": batch["global_mb_index"],
                "worker_rank": task["worker_rank"],
                "gradients": execution["gradients"],
            }
        )

    consumer_account = build_consumer_account(
        window_id=task["window_id"],
        worker_rank=task["worker_rank"],
        path_records=path_records,
        contributions=[{"gradients": item["gradients"]} for item in contributions],
        ordered_names=_WORKER_NAMES,
    )
    return {
        "window_id": task["window_id"],
        "worker_rank": task["worker_rank"],
        "pid": os.getpid(),
        "path_records": path_records,
        "step_records": step_records,
        "contributions": contributions,
        "consumer_account": consumer_account,
    }


def _fault_applies(fault: FaultSpec | None, window_id: int, names: tuple[str, ...]) -> bool:
    return bool(
        fault is not None
        and fault.name in names
        and fault.window_id == window_id
    )


def run_parallel_training(
    corpus_dir: str | Path,
    config: TrainConfig | None = None,
    out_dir: str | Path | None = None,
    fault: FaultSpec | None = None,
) -> dict[str, Any]:
    set_cpu_deterministic_threads()
    config = config or TrainConfig(mode="parallel")
    config = TrainConfig(**{**config.as_dict(), "mode": "parallel"})
    fault = fault or FaultSpec(name="none")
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
    fault_events: list[dict[str, Any]] = []
    worker_pids: dict[str, int] = {}
    param_version = 0
    commit_sequence = 0
    timer = Timer()
    context = mp.get_context("fork")

    pool = context.Pool(
        processes=config.worker_count,
        initializer=_worker_init,
        initargs=(config.as_dict(),),
    )
    try:
        for window in windows:
            window_id = window.window_id
            batches = window.microbatches
            state_dict = {name: parameter.detach().clone() for name, parameter in model.state_dict().items()}
            tasks: list[dict[str, Any]] = []
            for rank in range(config.worker_count):
                assigned = [batch for batch in batches if batch["assigned_worker"] == rank]
                tasks.append(
                    {
                        "window_id": window_id,
                        "worker_rank": rank,
                        "param_version": param_version,
                        "state_dict": state_dict,
                        "microbatches": assigned,
                    }
                )

            worker_results = pool.map(_worker_run_window, tasks)
            worker_results.sort(key=lambda item: item["worker_rank"])

            path_records: list[dict[str, Any]] = []
            consumer_accounts: list[dict[str, Any]] = []
            contribution_entries: list[tuple[int, int, str, dict[str, torch.Tensor]]] = []
            for result in worker_results:
                rank = int(result["worker_rank"])
                worker_pids[f"worker-{rank}"] = int(result["pid"])
                path_records.extend(result["path_records"])
                step_outputs.extend(result["step_records"])
                consumer_accounts.append(result["consumer_account"])
                for contribution in result["contributions"]:
                    contribution_entries.append(
                        (
                            int(contribution["global_mb_index"]),
                            int(contribution["worker_rank"]),
                            str(contribution["microbatch_id"]),
                            contribution["gradients"],
                        )
                    )

            path_records.sort(key=lambda row: (row["global_mb_index"], row["worker_rank"]))
            contribution_entries.sort(key=lambda item: item[0])

            if _fault_applies(fault, window_id, ("duplicate_shared_gradient", "missing_shared_gradient")):
                matching = [index for index, entry in enumerate(contribution_entries) if entry[1] == fault.rank]
                if not matching:
                    raise RuntimeError(f"fault {fault.name} found no path for worker {fault.rank} at window {window_id}")
                target_index = matching[0]
                target_entry = contribution_entries[target_index]
                if fault.name == "duplicate_shared_gradient":
                    contribution_entries.insert(target_index + 1, target_entry)
                    fault_events.append(
                        {
                            "type": "duplicate_shared_gradient",
                            "window_id": window_id,
                            "worker_rank": fault.rank,
                            "microbatch_id": target_entry[2],
                            "first_step_id": target_entry and None,
                        }
                    )
                    target_path = next(row for row in path_records if row["microbatch_id"] == target_entry[2])
                    fault_events[-1]["first_step_id"] = target_path["step_ids"][0]
                else:
                    removed = contribution_entries.pop(target_index)
                    target_path = next(row for row in path_records if row["microbatch_id"] == removed[2])
                    fault_events.append(
                        {
                            "type": "missing_shared_gradient",
                            "window_id": window_id,
                            "worker_rank": fault.rank,
                            "microbatch_id": removed[2],
                            "first_step_id": target_path["step_ids"][0],
                        }
                    )

            window_grad = accumulate_gradients(
                [entry[3] for entry in contribution_entries],
                ordered_names,
            )
            window_gradients.append({"window_id": window_id, "gradients": window_grad})

            gradient_ledger.extend(path_records)
            gradient_ledger.extend(consumer_accounts)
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
                path_records=path_records,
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

            if fault.name == "missing_optimizer_commit" and fault.window_id == window_id:
                fault_events.append(
                    {
                        "type": "missing_optimizer_commit",
                        "window_id": window_id,
                        "expected_commit_sequence": commit_sequence + 1,
                        "first_step_id": batches[0]["steps"][0]["step_id"],
                    }
                )
                continue

            commit_sequence += 1
            commit_row, param_version = apply_optimizer_commit(
                model=model,
                optimizer=optimizer,
                window={"microbatches": batches},
                window_id=window_id,
                window_gradients=window_grad,
                commit_sequence=commit_sequence,
                version_before=param_version,
                committed_by="multiprocess_coordinator",
                microbatch_size=config.microbatch_size,
                injected_fault=fault.name if fault.name != "none" else None,
            )
            commit_row["final_window"] = window_id == len(windows) - 1
            commit_ledger.append(commit_row)

            if fault.name == "double_optimizer_commit" and fault.window_id == window_id:
                commit_sequence += 1
                extra_row, param_version = apply_optimizer_commit(
                    model=model,
                    optimizer=optimizer,
                    window={"microbatches": batches},
                    window_id=window_id,
                    window_gradients=window_grad,
                    commit_sequence=commit_sequence,
                    version_before=param_version,
                    committed_by="multiprocess_coordinator",
                    microbatch_size=config.microbatch_size,
                    commit_kind="injected_duplicate_transition_commit",
                    injected_fault="double_optimizer_commit",
                )
                extra_row["final_window"] = window_id == len(windows) - 1
                commit_ledger.append(extra_row)
                fault_events.append(
                    {
                        "type": "double_optimizer_commit",
                        "window_id": window_id,
                        "commit_sequences": [commit_sequence - 1, commit_sequence],
                        "first_step_id": batches[0]["steps"][0]["step_id"],
                    }
                )
    finally:
        pool.close()
        pool.join()

    elapsed = timer.elapsed()
    step_outputs.sort(key=lambda row: (row["processing_seq"], row["step_id"]))
    stats = aggregate_weighted_stats(step_outputs)
    manifest = build_run_manifest(
        mode="parallel",
        config=config,
        resolved=resolved,
        boundary=boundary,
        window_count=len(windows),
        microbatch_count=sum(len(window.microbatches) for window in windows),
    )
    result: dict[str, Any] = {
        "mode": "parallel",
        "config": config.as_dict(),
        "manifest": manifest,
        "boundary": boundary,
        "step_outputs": step_outputs,
        "gradient_ledger": gradient_ledger,
        "commit_ledger": commit_ledger,
        "stats": stats,
        "resolved": resolved,
        "window_gradients": window_gradients,
        "runtime": {
            "timing": {"runner_wall_seconds": elapsed, "mode": "parallel"},
            "worker_pids": worker_pids,
            "parent_pid": os.getpid(),
            "worker_count": config.worker_count,
            "start_method": "fork",
        },
        "fault": {"name": fault.name, "events": fault_events},
    }
    if out_dir is not None:
        write_run_artifacts(out_dir, result)
    return result
