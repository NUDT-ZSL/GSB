from __future__ import annotations

import multiprocessing as mp
import os
import resource
import time
from dataclasses import dataclass
from typing import Any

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
class SingleRunResult:
    scores: np.ndarray
    model: RiskModel
    elapsed_seconds: float
    process_peak_rss_bytes: int
    compute_seconds: float
    coordinator_peak_rss_bytes: int


@dataclass
class ParallelRunResult:
    scores: np.ndarray
    model: RiskModel
    elapsed_seconds: float
    worker_peak_rss_bytes: int
    coordinator_peak_rss_bytes: int
    peak_process_rss_bytes: int
    world_size: int
    shard_order: str


def _rss_bytes() -> int:
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024


def _ensure_fork_context() -> mp.context.ForkContext:
    methods = mp.get_all_start_methods()
    if "fork" not in methods:
        raise RuntimeError("this verifier requires a POSIX fork multiprocessing context")
    return mp.get_context("fork")


def _ordered_indices(rank: int, world_size: int, sample_count: int, order: str) -> np.ndarray:
    indices = np.arange(rank, sample_count, world_size, dtype=np.int64)
    if order == "desc":
        indices = indices[::-1].copy()
    elif order != "asc":
        raise ValueError("shard order must be 'asc' or 'desc'")
    return indices


def _reference_worker(dataset: ElevatorDataset, connection: Any) -> None:
    torch.set_num_threads(1)
    try:
        started = time.perf_counter()
        indices = np.arange(dataset.sample_count, dtype=np.int64)
        features = extract_features(dataset, indices)
        statistics = partial_statistics(features, dataset.labels[indices])
        model = fit_discriminant_model(statistics)
        scores, _ = score_features(features, model)
        compute_seconds = time.perf_counter() - started
        connection.send(
            {
                "ok": True,
                "scores": scores,
                "model": model,
                "compute_seconds": compute_seconds,
                "rss_bytes": _rss_bytes(),
            }
        )
    except BaseException as exc:  # pragma: no cover - defensive process boundary
        connection.send({"ok": False, "error": repr(exc)})
        raise
    finally:
        connection.close()


def run_single_process_reference(dataset: ElevatorDataset) -> SingleRunResult:
    torch.set_num_threads(1)
    context = _ensure_fork_context()
    parent_connection, child_connection = context.Pipe(duplex=False)
    process = context.Process(
        target=_reference_worker,
        args=(dataset, child_connection),
        name="single-process-reference",
    )
    started = time.perf_counter()
    process.start()
    child_connection.close()
    try:
        _wait_for_payload(parent_connection, process, timeout=600.0)
        payload = parent_connection.recv()
    finally:
        parent_connection.close()
        process.join(timeout=10.0)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5.0)
    elapsed = time.perf_counter() - started
    if not payload.get("ok"):
        raise RuntimeError(f"single-process reference failed: {payload.get('error')}")
    return SingleRunResult(
        scores=np.asarray(payload["scores"], dtype=np.float64),
        model=payload["model"],
        elapsed_seconds=elapsed,
        process_peak_rss_bytes=int(payload["rss_bytes"]),
        compute_seconds=float(payload["compute_seconds"]),
        coordinator_peak_rss_bytes=_rss_bytes(),
    )


def _parallel_worker(
    rank: int,
    world_size: int,
    shard_order: str,
    dataset: ElevatorDataset,
    connection: Any,
) -> None:
    torch.set_num_threads(1)
    try:
        indices = _ordered_indices(rank, world_size, dataset.sample_count, shard_order)
        features = extract_features(dataset, indices)
        statistics = partial_statistics(features, dataset.labels[indices])
        connection.send(
            {
                "phase": "training",
                "rank": rank,
                "statistics": statistics,
                "rss_bytes": _rss_bytes(),
                "sample_count": int(indices.shape[0]),
            }
        )
        model = connection.recv()
        scores, _ = score_features(features, model)
        connection.send(
            {
                "phase": "scoring",
                "rank": rank,
                "indices": indices,
                "scores": scores,
                "rss_bytes": _rss_bytes(),
            }
        )
    except BaseException as exc:  # pragma: no cover - defensive process boundary
        try:
            connection.send({"phase": "error", "rank": rank, "error": repr(exc)})
        finally:
            raise
    finally:
        connection.close()


def _wait_for_payload(connection: Any, process: Any, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if connection.poll(0.1):
            return
        if not process.is_alive():
            # A final payload may still be buffered after process exit.
            if connection.poll(0.2):
                return
            raise RuntimeError(
                f"worker {process.name} exited without producing a result "
                f"(exitcode={process.exitcode})"
            )
    raise TimeoutError(f"timed out waiting for worker {process.name}")


def run_data_parallel(
    dataset: ElevatorDataset,
    world_size: int,
    shard_order: str,
) -> ParallelRunResult:
    if world_size < 2:
        raise ValueError("data-parallel execution requires world_size >= 2")
    if world_size > dataset.sample_count:
        raise ValueError("world_size exceeds the number of samples")
    torch.set_num_threads(1)
    context = _ensure_fork_context()
    processes: list[Any] = []
    connections: list[Any] = []
    child_connections: list[Any] = []
    worker_rss: list[int] = []
    started = time.perf_counter()
    try:
        for rank in range(world_size):
            # A duplex pipe is required because the worker receives the fitted model.
            parent_connection, child_connection = context.Pipe(duplex=True)
            process = context.Process(
                target=_parallel_worker,
                args=(rank, world_size, shard_order, dataset, child_connection),
                name=f"aligned-rank-{rank}",
            )
            process.start()
            child_connection.close()
            processes.append(process)
            connections.append(parent_connection)

        statistics_parts: list[SufficientStatistics] = []
        for rank, (connection, process) in enumerate(zip(connections, processes, strict=True)):
            _wait_for_payload(connection, process, timeout=600.0)
            payload = connection.recv()
            if payload.get("phase") == "error":
                raise RuntimeError(f"rank {rank} failed: {payload.get('error')}")
            if payload.get("phase") != "training" or int(payload.get("rank", -1)) != rank:
                raise RuntimeError("worker returned an unexpected training payload")
            statistics_parts.append(payload["statistics"])
            worker_rss.append(int(payload["rss_bytes"]))

        model = fit_discriminant_model(combine_statistics(statistics_parts))
        for connection in connections:
            connection.send(model)

        scores = np.empty(dataset.sample_count, dtype=np.float64)
        assigned = np.zeros(dataset.sample_count, dtype=np.int64)
        for rank, (connection, process) in enumerate(zip(connections, processes, strict=True)):
            _wait_for_payload(connection, process, timeout=600.0)
            payload = connection.recv()
            if payload.get("phase") == "error":
                raise RuntimeError(f"rank {rank} failed: {payload.get('error')}")
            if payload.get("phase") != "scoring" or int(payload.get("rank", -1)) != rank:
                raise RuntimeError("worker returned an unexpected scoring payload")
            indices = np.asarray(payload["indices"], dtype=np.int64)
            scores[indices] = np.asarray(payload["scores"], dtype=np.float64)
            assigned[indices] += 1
            worker_rss.append(int(payload["rss_bytes"]))

        if not np.all(assigned == 1):
            missing = int((assigned == 0).sum())
            duplicates = int((assigned > 1).sum())
            raise RuntimeError(
                f"parallel score assignment is not a partition: "
                f"{missing} missing, {duplicates} duplicated"
            )
        elapsed = time.perf_counter() - started
    finally:
        for connection in connections:
            connection.close()
        for process in processes:
            process.join(timeout=10.0)
            if process.is_alive():
                process.terminate()
                process.join(timeout=5.0)

    if not worker_rss:
        raise RuntimeError("no worker RSS measurements were received")
    coordinator_rss = _rss_bytes()
    peak_process = max(coordinator_rss, max(worker_rss))
    return ParallelRunResult(
        scores=scores,
        model=model,
        elapsed_seconds=elapsed,
        worker_peak_rss_bytes=max(worker_rss),
        coordinator_peak_rss_bytes=coordinator_rss,
        peak_process_rss_bytes=peak_process,
        world_size=world_size,
        shard_order=shard_order,
    )
