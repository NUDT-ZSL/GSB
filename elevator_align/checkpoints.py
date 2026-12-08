from __future__ import annotations

import json
import math
import multiprocessing as mp
import os
import signal
import time
from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np
import torch

from .data import ElevatorDataset
from .features import extract_features
from .model import (
    RiskModel,
    SufficientStatistics,
    combine_statistics,
    fit_discriminant_model,
    partial_statistics,
    score_features,
)


@dataclass
class ResumeResult:
    scores: np.ndarray
    model: RiskModel
    features: np.ndarray
    completed_batch_ids: list[str]
    resume_report: dict[str, Any]


def _ensure_fork_context() -> mp.context.ForkContext:
    if "fork" not in mp.get_all_start_methods():
        raise RuntimeError("checkpoint recovery requires the POSIX fork context")
    return mp.get_context("fork")


def _atomic_write_bytes(path: str, payload: bytes) -> None:
    temporary = f"{path}.tmp-{os.getpid()}"
    with open(temporary, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    directory_fd = os.open(os.path.dirname(path), os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _batch_paths(checkpoint_dir: str, batch_id: str) -> tuple[str, str]:
    return (
        os.path.join(checkpoint_dir, f"{batch_id}.npz"),
        os.path.join(checkpoint_dir, f"{batch_id}.json"),
    )


def _batch_indices(dataset: ElevatorDataset, batch_index: int, batch_size: int) -> np.ndarray:
    return np.arange(
        batch_index * batch_size,
        min((batch_index + 1) * batch_size, dataset.sample_count),
        dtype=np.int64,
    )


def _write_batch_checkpoint(
    dataset: ElevatorDataset,
    batch_index: int,
    batch_size: int,
    checkpoint_dir: str,
) -> str:
    batch_id = f"batch-{batch_index:04d}"
    indices = _batch_indices(dataset, batch_index, batch_size)
    features = extract_features(dataset, indices)
    statistics = partial_statistics(features, dataset.labels[indices])
    npz_path, ledger_path = _batch_paths(checkpoint_dir, batch_id)

    temporary_npz = f"{npz_path}.tmp-{os.getpid()}"
    with open(temporary_npz, "wb") as handle:
        np.savez_compressed(handle, features=features, indices=indices)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary_npz, npz_path)

    ledger = {
        "batch_id": batch_id,
        "batch_index": batch_index,
        "sample_count": int(indices.shape[0]),
        "n_positive": statistics.n_positive,
        "n_negative": statistics.n_negative,
        "feature_dim": int(features.shape[1]),
        "statistics": {
            "positive_sum": statistics.positive_sum.tolist(),
            "negative_sum": statistics.negative_sum.tolist(),
            "positive_square_sum": statistics.positive_square_sum.tolist(),
            "negative_square_sum": statistics.negative_square_sum.tolist(),
        },
        "samples": [
            {
                "sample_id": str(dataset.sample_ids[index]),
                "device_id": str(dataset.device_ids[index]),
                "site_id": str(dataset.site_ids[index]),
                "alert_level": int(dataset.alert_levels[index]),
                "canonical_index": int(index),
            }
            for index in indices.tolist()
        ],
        "score_status": "pending_model_fit",
    }
    _atomic_write_bytes(
        ledger_path,
        (json.dumps(ledger, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"),
    )
    return batch_id


def _checkpoint_worker(
    rank: int,
    dataset: ElevatorDataset,
    batch_size: int,
    batch_indices: list[int],
    checkpoint_dir: str,
    shard_order: str,
    kill_after_commits: int | None,
) -> None:
    torch.set_num_threads(1)
    ordered = sorted(batch_indices, reverse=shard_order == "desc")
    committed_here = 0
    for batch_index in ordered:
        batch_id = f"batch-{batch_index:04d}"
        _, ledger_path = _batch_paths(checkpoint_dir, batch_id)
        if os.path.exists(ledger_path):
            continue
        _write_batch_checkpoint(dataset, batch_index, batch_size, checkpoint_dir)
        committed_here += 1
        if kill_after_commits is not None and committed_here >= kill_after_commits:
            os.kill(os.getpid(), signal.SIGTERM)
            return


def run_checkpoint_phase(
    dataset: ElevatorDataset,
    checkpoint_dir: str,
    batch_size: int,
    world_size: int,
    shard_order: str,
    *,
    only_batch_indices: Iterable[int] | None = None,
    kill_rank: int | None = None,
    kill_after_commits: int = 2,
) -> dict[str, Any]:
    if world_size < 2:
        raise ValueError("checkpoint demonstration requires world_size >= 2")
    os.makedirs(checkpoint_dir, exist_ok=True)
    batch_count = int(math.ceil(dataset.sample_count / batch_size))
    if only_batch_indices is None:
        available = list(range(batch_count))
    else:
        available = sorted(int(index) for index in only_batch_indices)

    partitions = [available[rank::world_size] for rank in range(world_size)]
    context = _ensure_fork_context()
    processes = []
    started = time.perf_counter()
    for rank in range(world_size):
        process = context.Process(
            target=_checkpoint_worker,
            args=(
                rank,
                dataset,
                batch_size,
                partitions[rank],
                checkpoint_dir,
                shard_order,
                kill_after_commits if kill_rank is not None and rank == kill_rank else None,
            ),
            name=f"checkpoint-rank-{rank}",
        )
        process.start()
        processes.append(process)
    for process in processes:
        process.join(timeout=600.0)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5.0)
    elapsed = time.perf_counter() - started
    committed = _committed_batch_ids(checkpoint_dir)
    terminated = [
        {"rank": rank, "exitcode": process.exitcode, "terminated_by_signal": process.exitcode == -signal.SIGTERM}
        for rank, process in enumerate(processes)
    ]
    return {
        "batch_count_target": batch_count,
        "batch_count_available_before": len(available),
        "batch_count_committed_after": len(committed),
        "completed_batch_ids": committed,
        "worker_exit": terminated,
        "any_worker_terminated": any(item["terminated_by_signal"] for item in terminated),
        "elapsed_seconds": elapsed,
    }


def _committed_batch_ids(checkpoint_dir: str) -> list[str]:
    if not os.path.isdir(checkpoint_dir):
        return []
    batch_ids = []
    for name in os.listdir(checkpoint_dir):
        if name.endswith(".json") and name.startswith("batch-"):
            batch_ids.append(name[: -len(".json")])
    return sorted(batch_ids)


def _load_batches(checkpoint_dir: str) -> dict[str, dict[str, Any]]:
    loaded: dict[str, dict[str, Any]] = {}
    for batch_id in _committed_batch_ids(checkpoint_dir):
        ledger_path = os.path.join(checkpoint_dir, f"{batch_id}.json")
        npz_path = os.path.join(checkpoint_dir, f"{batch_id}.npz")
        if not os.path.exists(npz_path):
            raise RuntimeError(f"committed ledger {batch_id} has no feature payload")
        with open(ledger_path, "r", encoding="utf-8") as handle:
            ledger = json.load(handle)
        with np.load(npz_path, allow_pickle=False) as payload:
            features = np.asarray(payload["features"], dtype=np.int64)
            indices = np.asarray(payload["indices"], dtype=np.int64)
        if batch_id in loaded:
            raise RuntimeError(f"duplicate committed batch {batch_id}")
        if features.shape[0] != ledger["sample_count"] or indices.shape[0] != ledger["sample_count"]:
            raise RuntimeError(f"checkpoint {batch_id} sample count does not match its ledger")
        loaded[batch_id] = {
            "ledger": ledger,
            "features": features,
            "indices": indices,
        }
    return loaded


def _statistics_from_batches(
    batches: dict[str, dict[str, Any]],
) -> tuple[SufficientStatistics, list[str]]:
    ordered_ids = sorted(batches)
    parts = []
    for batch_id in ordered_ids:
        ledger = batches[batch_id]["ledger"]
        stats = ledger["statistics"]
        parts.append(
            SufficientStatistics(
                n_positive=int(ledger["n_positive"]),
                n_negative=int(ledger["n_negative"]),
                positive_sum=np.asarray(stats["positive_sum"], dtype=np.int64),
                negative_sum=np.asarray(stats["negative_sum"], dtype=np.int64),
                positive_square_sum=np.asarray(
                    stats["positive_square_sum"], dtype=np.int64
                ),
                negative_square_sum=np.asarray(
                    stats["negative_square_sum"], dtype=np.int64
                ),
            )
        )
    return combine_statistics(parts), ordered_ids


def resume_from_checkpoints(
    dataset: ElevatorDataset,
    checkpoint_dir: str,
    batch_size: int,
    world_size: int,
    shard_order: str,
) -> ResumeResult:
    batch_count = int(math.ceil(dataset.sample_count / batch_size))
    expected_batch_ids = [f"batch-{index:04d}" for index in range(batch_count)]
    before = _load_batches(checkpoint_dir)
    missing = [
        int(batch_id.rsplit("-", 1)[1])
        for batch_id in expected_batch_ids
        if batch_id not in before
    ]
    phase_report = {
        "completed_before_resume": len(before),
        "missing_before_resume": len(missing),
    }
    if missing:
        phase_report["resume_phase"] = run_checkpoint_phase(
            dataset,
            checkpoint_dir,
            batch_size,
            world_size,
            shard_order,
            only_batch_indices=missing,
        )
    else:
        phase_report["resume_phase"] = {
            "batch_count_available_before": 0,
            "batch_count_committed_after": len(before),
            "completed_batch_ids": sorted(before),
            "any_worker_terminated": False,
            "elapsed_seconds": 0.0,
        }

    batches = _load_batches(checkpoint_dir)
    if sorted(batches) != sorted(expected_batch_ids):
        missing_after = sorted(set(expected_batch_ids) - set(batches))
        raise RuntimeError(f"resume is incomplete; missing batches: {missing_after}")
    duplicate_batch_ids = set()
    seen = set()
    for batch_id in sorted(batches):
        if batch_id in seen:
            duplicate_batch_ids.add(batch_id)
        seen.add(batch_id)
        sample_ids = [row["sample_id"] for row in batches[batch_id]["ledger"]["samples"]]
        if len(sample_ids) != len(set(sample_ids)):
            raise RuntimeError(f"duplicate sample IDs inside checkpoint {batch_id}")

    statistics, ordered_ids = _statistics_from_batches(batches)
    model = fit_discriminant_model(statistics)
    features_all = np.empty((dataset.sample_count, dataset.feature_dim), dtype=np.int64)
    filled = np.zeros(dataset.sample_count, dtype=np.int64)
    for batch_id in ordered_ids:
        item = batches[batch_id]
        indices = item["indices"]
        features_all[indices] = item["features"]
        filled[indices] += 1
    if not np.all(filled == 1):
        raise RuntimeError("checkpoint features do not form an exact sample partition")
    scores, _ = score_features(features_all, model)
    phase_report.update(
        {
            "completed_after_resume": len(batches),
            "expected_batch_count": batch_count,
            "duplicate_batch_count": len(duplicate_batch_ids),
            "completed_unique_sample_count": int((filled == 1).sum()),
            "completed_batches_accounted_once": len(batches) == batch_count,
        }
    )
    return ResumeResult(
        scores=scores,
        model=model,
        features=features_all,
        completed_batch_ids=ordered_ids,
        resume_report=phase_report,
    )
