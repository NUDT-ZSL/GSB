from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import torch

from .config import TrainConfig
from .io_utils import canonical_json, sha256_file, sha256_text
from .model import state_digest


def corpus_fingerprint(resolved: dict[str, Any]) -> dict[str, str]:
    root = Path(resolved["root"])
    return {
        "corpus_dir": str(root),
        "corpus_manifest_sha256": sha256_file(root / "corpus_manifest.json"),
        "arrival_events_sha256": sha256_file(root / "arrival_events.jsonl"),
        "quota_credentials_sha256": sha256_file(root / "quota_credentials.jsonl"),
    }


def arrival_order_digest(resolved: dict[str, Any]) -> str:
    return sha256_text(canonical_json(resolved["manifest"]["arrival_plan"]["arrival_order"]))


def build_run_manifest(
    *,
    mode: str,
    config: TrainConfig,
    resolved: dict[str, Any],
    boundary: dict[str, Any],
    window_count: int,
    microbatch_count: int,
) -> dict[str, Any]:
    return {
        "schema": "spacecraft-training-run-manifest/v1",
        "mode": mode,
        "deterministic": True,
        "torch_version": torch.__version__,
        "cpu_threads": torch.get_num_threads(),
        "config": config.as_dict(),
        "corpus": corpus_fingerprint(resolved),
        "arrival_order_sha256": arrival_order_digest(resolved),
        "boundary": boundary,
        "window_count": window_count,
        "microbatch_count": microbatch_count,
        "admitted_step_count": len(resolved["admitted"]),
        "resolution_counts": resolved["counts"],
    }


def apply_optimizer_commit(
    *,
    model: torch.nn.Module,
    optimizer: torch.optim.Optimizer,
    window: dict[str, Any],
    window_id: int,
    window_gradients: dict[str, torch.Tensor],
    commit_sequence: int,
    version_before: int,
    committed_by: str,
    microbatch_size: int,
    commit_kind: str = "normal",
    injected_fault: str | None = None,
) -> tuple[dict[str, Any], int]:
    model.zero_grad(set_to_none=True)
    for name, parameter in model.named_parameters():
        parameter.grad = window_gradients[name].detach().clone()

    digest_before = state_digest(model)
    optimizer.step()
    version_after = version_before + 1
    digest_after = state_digest(model)

    last_batch = window["microbatches"][-1]
    row = {
        "record_type": "optimizer_commit",
        "commit_sequence": commit_sequence,
        "commit_kind": commit_kind,
        "injected_fault": injected_fault,
        "window_id": window_id,
        "committed_by": committed_by,
        "optimizer": "torch.optim.SGD",
        "learning_rate": optimizer.param_groups[0]["lr"],
        "param_version_before": version_before,
        "param_version_after": version_after,
        "param_version_sequence": list(range(version_after + 1)),
        "microbatch_count": len(window["microbatches"]),
        "effective_step_count": sum(len(batch["steps"]) for batch in window["microbatches"]),
        "tail_microbatch_step_count": len(last_batch["steps"]),
        "partial_microbatch_tail": len(last_batch["steps"]) < microbatch_size,
        "final_window": False,
        "reduction_account_id": f"RED-W{window_id:03d}-WINDOW",
        "parameter_digest_before": digest_before,
        "parameter_digest_after": digest_after,
    }
    return row, version_after


class Timer:
    def __init__(self) -> None:
        self.started = time.perf_counter()

    def elapsed(self) -> float:
        return time.perf_counter() - self.started
