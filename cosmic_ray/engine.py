from __future__ import annotations

import datetime as _datetime
import json
import math
import multiprocessing as std_mp
import os
import resource
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.distributed as dist
import torch.multiprocessing as torch_mp

from .data import PreparedData, prepare_dataset, prepared_summary
from .model import (
    build_model,
    flatten_gradients,
    gradient_denominator,
    parameter_layout,
    poisson_nll_sum,
)


@dataclass
class TrainConfig:
    accum_window: int = 512
    micro_batch: int = 8
    world_size: int = 1
    epochs: int = 16
    learning_rate: float = 0.01
    seed: int = 20261211
    hidden: int = 64
    threads: int = 1
    order: str = "id"
    l2: float = 0.0
    mode: str = "reference"

    def validate(self) -> None:
        if self.accum_window <= 0:
            raise ValueError("accum_window must be positive")
        if self.micro_batch <= 0:
            raise ValueError("micro_batch must be positive")
        if self.world_size <= 0:
            raise ValueError("world_size must be positive")
        if self.epochs <= 0:
            raise ValueError("epochs must be positive")
        if self.learning_rate <= 0:
            raise ValueError("learning_rate must be positive")
        if self.threads <= 0:
            raise ValueError("threads must be positive")
        if self.mode not in {"reference", "distributed"}:
            raise ValueError("mode must be 'reference' or 'distributed'")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TrainingRun:
    output_dir: Path
    checkpoint_path: Path
    result_path: Path
    result: dict[str, Any]


def _peak_rss_mib() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return float(usage) / 1024.0


def _configure_runtime(config: TrainConfig) -> None:
    os.environ.setdefault("OMP_NUM_THREADS", str(config.threads))
    os.environ.setdefault("MKL_NUM_THREADS", str(config.threads))
    torch.set_num_threads(config.threads)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        pass
    torch.use_deterministic_algorithms(True)
    try:
        torch.backends.mkldnn.enabled = False
    except AttributeError:
        pass
    torch.manual_seed(config.seed)
    np.random.seed(config.seed)


def _optimizer(model: torch.nn.Module, config: TrainConfig) -> torch.optim.Optimizer:
    return torch.optim.Adam(
        model.parameters(),
        lr=config.learning_rate,
        betas=(0.9, 0.999),
        eps=1e-8,
        weight_decay=0.0,
        foreach=False,
        fused=False,
    )


def _loss_for_indices(
    model: torch.nn.Module,
    data: PreparedData,
    indices: np.ndarray,
    denominator: float,
    l2: float,
) -> torch.Tensor:
    indices = np.asarray(indices, dtype=np.int64).reshape(-1)
    features = torch.from_numpy(
        np.asarray(data.features[indices], dtype=np.float64).reshape(len(indices), -1)
    )
    events = torch.from_numpy(
        np.asarray(data.weighted_event_array[indices], dtype=np.float64).reshape(-1)
    )
    exposure = torch.from_numpy(
        np.asarray(data.effective_exposure_array[indices], dtype=np.float64).reshape(-1)
    )
    return poisson_nll_sum(model, features, events, exposure, l2=l2) / denominator


def _write_checkpoint(
    output_dir: Path,
    model: torch.nn.Module,
    optimizer: torch.optim.Optimizer,
    data: PreparedData,
    config: TrainConfig,
) -> Path:
    path = output_dir / "checkpoint.pt"
    temporary = output_dir / ".checkpoint.pt.tmp"
    state = {
        key: value.detach().cpu().clone()
        for key, value in model.state_dict().items()
    }
    names, sizes, parameter_count = parameter_layout(model)
    payload = {
        "schema_version": 1,
        "model_state_dict": state,
        "optimizer_state_dict": optimizer.state_dict(),
        "config": config.to_dict(),
        "dataset_fingerprint": data.fingerprint,
        "parameter_names": names,
        "parameter_sizes": sizes,
        "parameter_count": parameter_count,
    }
    torch.save(payload, temporary)
    temporary.replace(path)
    return path


def _current_gradient_trace(model: torch.nn.Module) -> np.ndarray:
    return flatten_gradients(model).numpy().astype(np.float32, copy=False)


def _save_layout(path: Path, names: list[str], sizes: list[int]) -> None:
    path.write_text(
        json.dumps(
            {
                "parameter_names": names,
                "parameter_sizes": sizes,
                "parameter_count": int(sum(sizes)),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )


def _prepare_run_dir(output_dir: str | Path) -> Path:
    path = Path(output_dir)
    path.mkdir(parents=True, exist_ok=True)
    for stale in path.glob("rank_*.json"):
        stale.unlink()
    for stale in path.glob("local_grad_trace_rank_*.npz"):
        stale.unlink()
    for stale in (path / ".dist_init", path / "global_grad_trace.npz"):
        if stale.exists():
            stale.unlink()
    return path


def _finalize_run(
    output_dir: Path,
    data: PreparedData,
    config: TrainConfig,
    model: torch.nn.Module,
    optimizer: torch.optim.Optimizer,
    started_at: float,
    prepare_seconds: float,
    extra: dict[str, Any] | None = None,
) -> TrainingRun:
    from .audit import write_run_artifacts

    train_seconds = time.perf_counter() - started_at
    checkpoint = _write_checkpoint(output_dir, model, optimizer, data, config)
    result: dict[str, Any] = {
        "schema_version": 1,
        "mode": config.mode,
        "config": config.to_dict(),
        "dataset": prepared_summary(data),
        "prepare_seconds": prepare_seconds,
        "train_seconds": train_seconds,
        "total_seconds": prepare_seconds + train_seconds,
        "peak_rss_mib": _peak_rss_mib(),
        "checkpoint": checkpoint.name,
    }
    if extra:
        result.update(extra)
    result_path = output_dir / "run_result.json"
    result_path.write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    write_run_artifacts(output_dir, data, config, result)
    return TrainingRun(output_dir, checkpoint, result_path, result)


def train_reference(
    data: PreparedData,
    config: TrainConfig,
    output_dir: str | Path,
    *,
    started_at: float | None = None,
    prepare_seconds: float = 0.0,
) -> TrainingRun:
    config = TrainConfig(**{**config.to_dict(), "mode": "reference", "world_size": 1})
    config.validate()
    if data.accum_window != config.accum_window:
        raise ValueError(
            "prepared data window size does not match the training config"
        )
    _configure_runtime(config)
    output_dir = _prepare_run_dir(output_dir)
    model = build_model(config.seed, config.hidden)
    optimizer = _optimizer(model, config)
    names, sizes, parameter_count = parameter_layout(model)
    _save_layout(output_dir / "parameter_layout.json", names, sizes)
    denominator = gradient_denominator(
        data.total_weighted_events, data.total_valid_segments
    )
    traces = np.zeros((len(data.windows), parameter_count), dtype=np.float32)
    epoch_seconds: list[float] = []
    window_seconds: list[list[float]] = []
    if started_at is None:
        started_at = time.perf_counter()
    for epoch in range(config.epochs):
        epoch_started = time.perf_counter()
        optimizer.zero_grad(set_to_none=True)
        epoch_windows: list[float] = []
        for window in data.windows:
            window_started = time.perf_counter()
            indices = np.asarray(window.valid_indices, dtype=np.int64)
            for start in range(0, int(indices.size), config.micro_batch):
                micro = indices[start : start + config.micro_batch]
                if not micro.size:
                    continue
                loss = _loss_for_indices(
                    model, data, micro, denominator, config.l2
                )
                loss.backward()
            if epoch == config.epochs - 1:
                traces[window.window_id] = _current_gradient_trace(model)
            epoch_windows.append(time.perf_counter() - window_started)
        optimizer.step()
        epoch_seconds.append(time.perf_counter() - epoch_started)
        window_seconds.append(epoch_windows)
    np.savez_compressed(
        output_dir / "reference_grad_trace.npz", gradients=traces, parameter_count=parameter_count
    )
    extra = {
        "epoch_seconds": epoch_seconds,
        "window_seconds": window_seconds,
        "parameter_count": parameter_count,
        "process_peak_rss_mib": {"rank_0": _peak_rss_mib()},
    }
    return _finalize_run(
        output_dir,
        data,
        config,
        model,
        optimizer,
        started_at,
        prepare_seconds,
        extra,
    )


_DISTRIBUTED_CONTEXT: dict[str, Any] = {}


def _distributed_worker(
    rank: int,
    world_size: int,
    output_dir: str,
    init_file: str,
) -> None:
    context = _DISTRIBUTED_CONTEXT
    data: PreparedData = context["data"]
    config: TrainConfig = context["config"]
    torch.set_num_threads(config.threads)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        pass
    torch.use_deterministic_algorithms(True)
    torch.manual_seed(config.seed)
    np.random.seed(config.seed)
    started_at = time.perf_counter()
    dist.init_process_group(
        backend="gloo",
        init_method=Path(init_file).resolve().as_uri(),
        rank=rank,
        world_size=world_size,
        timeout=_datetime.timedelta(minutes=30),
    )
    model = build_model(config.seed, config.hidden)
    optimizer = _optimizer(model, config)
    names, sizes, parameter_count = parameter_layout(model)
    denominator = gradient_denominator(
        data.total_weighted_events, data.total_valid_segments
    )
    local_traces = np.zeros(
        (len(data.windows), parameter_count), dtype=np.float32
    )
    epoch_seconds: list[float] = []
    local_window_stats: list[dict[str, Any]] = []
    try:
        for epoch in range(config.epochs):
            epoch_started = time.perf_counter()
            optimizer.zero_grad(set_to_none=True)
            previous_local = np.zeros(parameter_count, dtype=np.float32)
            for window in data.windows:
                local_indices = np.asarray(
                    [
                        index
                        for index in window.valid_indices
                        if index % world_size == rank
                    ],
                    dtype=np.int64,
                )
                for start in range(0, int(local_indices.size), config.micro_batch):
                    micro = local_indices[start : start + config.micro_batch]
                    if micro.size:
                        loss = _loss_for_indices(
                            model, data, micro, denominator, config.l2
                        )
                        loss.backward()

                current_local = _current_gradient_trace(model)
                local_traces[window.window_id] = current_local - previous_local
                previous_local = current_local

                valid_set = set(window.valid_indices)
                invalid_set = set(window.invalid_indices)
                assigned = [
                    index
                    for index in window.segment_indices
                    if index % world_size == rank
                ]
                assigned_valid = [index for index in assigned if index in valid_set]
                assigned_invalid = [
                    index for index in assigned if index in invalid_set
                ]
                if epoch == 0:
                    local_window_stats.append(
                        {
                            "window_id": window.window_id,
                            "segment_count": len(assigned),
                            "valid_segment_count": len(assigned_valid),
                            "invalid_exposure_removed": len(assigned_invalid),
                            "weighted_event_sum": math.fsum(
                                data.records[index].effective_events
                                for index in assigned_valid
                            ),
                            "invalid_effective_exposure_seconds": math.fsum(
                                data.records[index].effective_exposure
                                for index in assigned_invalid
                            ),
                            "duplicate_returns_suppressed": sum(
                                data.records[index].duplicate_rows_suppressed
                                for index in assigned
                            ),
                        }
                    )
            for parameter in model.parameters():
                if parameter.grad is None:
                    parameter.grad = torch.zeros_like(parameter)
            for parameter in model.parameters():
                dist.all_reduce(parameter.grad, op=dist.ReduceOp.SUM)
            optimizer.step()
            epoch_seconds.append(time.perf_counter() - epoch_started)

        np.savez_compressed(
            Path(output_dir) / f"local_grad_trace_rank_{rank}.npz",
            gradients=local_traces,
        )
        if rank == 0:
            _write_checkpoint(
                Path(output_dir), model, optimizer, data, config
            )
            _save_layout(Path(output_dir) / "parameter_layout.json", names, sizes)
        rank_result = {
            "rank": rank,
            "world_size": world_size,
            "train_seconds": time.perf_counter() - started_at,
            "epoch_seconds": epoch_seconds,
            "local_window_stats": local_window_stats,
            "peak_rss_mib": _peak_rss_mib(),
            "parameter_count": parameter_count,
        }
        (Path(output_dir) / f"rank_{rank}.json").write_text(
            json.dumps(rank_result, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        dist.barrier()
    finally:
        if dist.is_initialized():
            dist.destroy_process_group()


def train_distributed(
    data: PreparedData,
    config: TrainConfig,
    output_dir: str | Path,
    *,
    started_at: float | None = None,
    prepare_seconds: float = 0.0,
) -> TrainingRun:
    config = TrainConfig(**{**config.to_dict(), "mode": "distributed"})
    config.validate()
    if config.world_size < 2:
        raise ValueError("distributed training requires world_size >= 2")
    if data.accum_window != config.accum_window:
        raise ValueError(
            "prepared data window size does not match the training config"
        )
    _configure_runtime(config)
    output_dir = _prepare_run_dir(output_dir)
    init_file = output_dir / ".dist_init"
    if started_at is None:
        started_at = time.perf_counter()
    _DISTRIBUTED_CONTEXT.clear()
    _DISTRIBUTED_CONTEXT.update({"data": data, "config": config})
    context = std_mp.get_context("fork")
    torch_mp.start_processes(
        _distributed_worker,
        args=(config.world_size, str(output_dir), str(init_file)),
        nprocs=config.world_size,
        join=True,
        start_method=context.get_start_method(),
    )
    rank_results = []
    for rank in range(config.world_size):
        path = output_dir / f"rank_{rank}.json"
        if not path.exists():
            raise RuntimeError(f"data-parallel rank {rank} did not produce a result")
        rank_results.append(json.loads(path.read_text(encoding="utf-8")))
    model = build_model(config.seed, config.hidden)
    optimizer = _optimizer(model, config)
    checkpoint_path = output_dir / "checkpoint.pt"
    payload = torch.load(checkpoint_path, map_location="cpu", weights_only=False)
    model.load_state_dict(payload["model_state_dict"])
    optimizer.load_state_dict(payload["optimizer_state_dict"])
    names, sizes, parameter_count = parameter_layout(model)
    observed: list[dict[str, Any]] = []
    for window in data.windows:
        rows = [
            rank["local_window_stats"][window.window_id] for rank in rank_results
        ]
        observed.append(
            {
                "window_id": window.window_id,
                "segment_count": sum(row["segment_count"] for row in rows),
                "valid_segment_count": sum(
                    row["valid_segment_count"] for row in rows
                ),
                "invalid_exposure_removed": sum(
                    row["invalid_exposure_removed"] for row in rows
                ),
                "weighted_event_sum": math.fsum(
                    row["weighted_event_sum"] for row in rows
                ),
                "invalid_effective_exposure_seconds": math.fsum(
                    row["invalid_effective_exposure_seconds"] for row in rows
                ),
                "duplicate_returns_suppressed": sum(
                    row["duplicate_returns_suppressed"] for row in rows
                ),
            }
        )
    extra = {
        "rank_results": rank_results,
        "process_peak_rss_mib": {
            f"rank_{rank}": result["peak_rss_mib"]
            for rank, result in enumerate(rank_results)
        },
        "observed_shard_accounting": observed,
        "parameter_count": parameter_count,
    }
    if init_file.exists():
        init_file.unlink()
    return _finalize_run(
        output_dir,
        data,
        config,
        model,
        optimizer,
        started_at,
        prepare_seconds,
        extra,
    )


def run_reference(
    source: str | Path | PreparedData,
    config: TrainConfig,
    output_dir: str | Path,
) -> TrainingRun:
    prepare_started = time.perf_counter()
    if isinstance(source, PreparedData):
        data = source
    else:
        data = prepare_dataset(source, config.accum_window, config.order)
    prepare_seconds = time.perf_counter() - prepare_started
    started_at = time.perf_counter()
    return train_reference(
        data,
        config,
        output_dir,
        started_at=started_at,
        prepare_seconds=prepare_seconds,
    )


def run_distributed(
    source: str | Path | PreparedData,
    config: TrainConfig,
    output_dir: str | Path,
) -> TrainingRun:
    prepare_started = time.perf_counter()
    if isinstance(source, PreparedData):
        data = source
    else:
        data = prepare_dataset(source, config.accum_window, config.order)
    prepare_seconds = time.perf_counter() - prepare_started
    started_at = time.perf_counter()
    return train_distributed(
        data,
        config,
        output_dir,
        started_at=started_at,
        prepare_seconds=prepare_seconds,
    )
