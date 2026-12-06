from __future__ import annotations

import copy
import datetime
import io
import math
import multiprocessing as mp
import os
import socket
import time
import traceback
from pathlib import Path

import torch
from torch import distributed as dist

from .batches import CorpusStore, collate_entries, load_training_schedule
from .config import ensure_dir, read_json, write_json
from .deterministic import configure_determinism, tensor_state_hash, value_hash
from .model import (
    TP_COMM_STATS,
    TransformerConfig,
    build_model,
    load_full_state_into_model,
    masked_lm_loss,
    reset_tp_comm_stats,
    sharding_summary,
)
from .tokenizer import DomainTokenizer
from .trainer import evaluate_model
from .batches import build_validation_sets


def loopback_port_preflight() -> dict:
    """Allocate and confirm a currently unused localhost TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.listen(1)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
        check.settimeout(0.2)
        in_use = check.connect_ex(("127.0.0.1", port)) == 0
    return {
        "host": "127.0.0.1",
        "port": port,
        "available_after_release": not in_use,
    }


def _synchronize_replicated_gradients(
    model: torch.nn.Module,
    summary,
    world_size: int,
) -> int:
    count = 0
    for name, parameter in model.named_parameters():
        if name in summary.replicated_keys and parameter.grad is not None:
            dist.all_reduce(parameter.grad, op=dist.ReduceOp.SUM)
            parameter.grad.div_(world_size)
            count += 1
    return count


def _global_gradient_norm(model: torch.nn.Module, summary, world_size: int) -> float:
    sharded_square = 0.0
    replicated_square = 0.0
    for name, parameter in model.named_parameters():
        if parameter.grad is None:
            continue
        value = float(parameter.grad.square().sum())
        if name in summary.replicated_keys:
            replicated_square += value
        else:
            sharded_square += value
    tensor = torch.tensor(sharded_square, dtype=torch.float64)
    dist.all_reduce(tensor, op=dist.ReduceOp.SUM)
    return math.sqrt(float(tensor) + replicated_square)


def _local_state(model: torch.nn.Module) -> dict[str, torch.Tensor]:
    return {name: value.detach().cpu().clone() for name, value in model.state_dict().items()}


def _local_gradients(model: torch.nn.Module) -> dict[str, torch.Tensor]:
    return {
        name: parameter.grad.detach().cpu().clone()
        for name, parameter in model.named_parameters()
        if parameter.grad is not None
    }


def _save_rank_checkpoint(
    path: Path,
    rank: int,
    model: torch.nn.Module,
    optimizer: torch.optim.Optimizer | None,
    next_update: int,
    init_snapshot_hash: str,
    sample_order_hash: str,
) -> dict:
    state = _local_state(model)
    payload = {
        "rank": rank,
        "next_update": next_update,
        "model_state": state,
        "optimizer_state": optimizer.state_dict() if optimizer is not None else None,
        "state_hash": tensor_state_hash(state),
        "init_snapshot_hash": init_snapshot_hash,
        "sample_order_hash": sample_order_hash,
    }
    torch.save(payload, path)
    return {
        "rank": rank,
        "path": str(path),
        "state_hash": payload["state_hash"],
        "next_update": next_update,
    }


def _tp_worker(
    rank: int,
    world_size: int,
    port: int,
    result_queue,
    payload: dict,
) -> None:
    try:
        configure_determinism(int(payload["seed"]))
        dist.init_process_group(
            backend="gloo",
            init_method=f"tcp://127.0.0.1:{port}",
            rank=rank,
            world_size=world_size,
            timeout=datetime.timedelta(seconds=120),
        )
        model_config_dict = payload["model_config"]
        config = TransformerConfig.from_dict(model_config_dict["architecture"])
        tokenizer = DomainTokenizer.load(
            payload["tokenizer_path"],
            max_seq_len=config.max_seq_len,
        )
        corpus = CorpusStore.load(Path(payload["data_dir"]))
        schedule = load_training_schedule(payload["data_dir"])
        mask_probability = float(model_config_dict["training"]["mask_probability"])
        initial_state = payload["initial_state"]
        model = build_model(
            config,
            seed=int(payload["seed"]),
            rank=rank,
            world_size=world_size,
            tensor_parallel=True,
        )
        load_full_state_into_model(
            model,
            initial_state,
            rank=rank,
            world_size=world_size,
            tensor_parallel=True,
        )
        summary = sharding_summary(initial_state, tensor_parallel=True)
        optimizer = None
        if payload["mode"] == "train":
            optimizer = torch.optim.AdamW(
                model.parameters(),
                lr=float(model_config_dict["training"]["learning_rate"]),
                weight_decay=float(model_config_dict["training"]["weight_decay"]),
            )
        start_update = int(payload["start_update"])
        run_dir = Path(payload["run_dir"])
        rank_dir = ensure_dir(run_dir / "shards" / f"rank_{rank}")
        checkpoint_path = rank_dir / "checkpoint.pt"
        if payload.get("resume"):
            checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=False)
            if checkpoint["init_snapshot_hash"] != payload["init_snapshot_hash"]:
                raise ValueError("rank checkpoint initial snapshot mismatch")
            if checkpoint["sample_order_hash"] != schedule["sample_order_hash"]:
                raise ValueError("rank checkpoint sample order mismatch")
            model.load_state_dict(checkpoint["model_state"])
            if optimizer is not None:
                optimizer.load_state_dict(checkpoint["optimizer_state"])
            start_update = int(checkpoint["next_update"])
        end_update = int(payload["end_update"])
        if payload["mode"] == "probe":
            end_update = min(int(payload["probe_updates"]), len(schedule["updates"]))
            start_update = 0

        losses: list[dict] = []
        sync_log: list[dict] = []
        local_gradient_snapshots: list[dict[str, torch.Tensor]] = []
        local_state_snapshots: list[dict[str, torch.Tensor]] = []
        snapshot_refs: list[dict] = []
        step_durations: list[float] = []
        start_wall = time.perf_counter()

        for update_index in range(start_update, end_update):
            update = schedule["updates"][update_index]
            batch = collate_entries(
                update["samples"],
                corpus,
                tokenizer,
                mask_probability,
            )
            active = int(batch["active_mask_count"])
            if active <= 0:
                raise RuntimeError("training batch has no active masked tokens")
            step_start = time.perf_counter()
            reset_tp_comm_stats()
            model.zero_grad(set_to_none=True)
            logits = model(batch["input_ids"])
            sum_loss = masked_lm_loss(logits, batch["labels"], reduction="sum")
            scaled_loss = sum_loss / active
            scaled_loss.backward()
            replicated_grad_reductions = _synchronize_replicated_gradients(
                model,
                summary,
                world_size,
            )
            gradient_norm = _global_gradient_norm(model, summary, world_size)
            stats = dict(TP_COMM_STATS)
            measured_loss = float(sum_loss.detach()) / active

            if payload["mode"] == "probe":
                local_gradient_snapshots.append(_local_gradients(model))
                local_state_snapshots.append(_local_state(model))
            else:
                optimizer.step()
                snapshot_path = rank_dir / f"step_{update_index:04d}.pt"
                snapshot_state = _local_state(model)
                torch.save(snapshot_state, snapshot_path)
                snapshot_refs.append(
                    {
                        "step": update_index,
                        "rank": rank,
                        "path": str(snapshot_path.relative_to(run_dir)),
                        "state_hash": tensor_state_hash(snapshot_state),
                    }
                )
                optimizer.zero_grad(set_to_none=True)

            losses.append(
                {
                    "step": update_index,
                    "stage_index": update["stage_index"],
                    "stage": update["stage"],
                    "loss": measured_loss,
                    "gradient_norm": gradient_norm,
                    "samples": [sample["sample_id"] for sample in update["samples"]],
                }
            )
            sync_log.append(
                {
                    "step": update_index,
                    "tensor_parallel_world_size": world_size,
                    "row_parallel_forward_all_reduce": stats["row_parallel_forward_all_reduce"],
                    "column_parallel_input_grad_all_reduce": stats[
                        "column_parallel_input_grad_all_reduce"
                    ],
                    "replicated_parameter_grad_all_reduce": replicated_grad_reductions,
                    "sharded_weight_update": "local_shard_only_after_activation_gradient_reduction",
                    "assembled_gradient_norm_all_reduce": True,
                }
            )
            step_durations.append(time.perf_counter() - step_start)

        if payload["mode"] == "train":
            checkpoint_ref = _save_rank_checkpoint(
                checkpoint_path,
                rank,
                model,
                optimizer,
                end_update,
                payload["init_snapshot_hash"],
                schedule["sample_order_hash"],
            )
            result = {
                "rank": rank,
                "mode": "train",
                "losses": losses,
                "sync_log": sync_log,
                "snapshot_refs": snapshot_refs,
                "final_state": _local_state(model),
                "checkpoint_ref": checkpoint_ref,
                "elapsed_seconds": time.perf_counter() - start_wall,
                "step_durations": step_durations,
                "next_update": end_update,
                "comm_stats": dict(TP_COMM_STATS),
            }
        else:
            result = {
                "rank": rank,
                "mode": "probe",
                "losses": losses,
                "sync_log": sync_log,
                "states": local_state_snapshots,
                "gradients": local_gradient_snapshots,
                "elapsed_seconds": time.perf_counter() - start_wall,
                "comm_stats": dict(TP_COMM_STATS),
            }
        buffer = io.BytesIO()
        torch.save(result, buffer)
        result_queue.put(buffer.getvalue())
    except Exception:
        buffer = io.BytesIO()
        torch.save({"rank": rank, "error": traceback.format_exc()}, buffer)
        result_queue.put(buffer.getvalue())
    finally:
        if dist.is_available() and dist.is_initialized():
            dist.destroy_process_group()


def _launch_tp_workers(payload: dict, world_size: int, timeout_seconds: int = 300) -> dict[int, dict]:
    preflight = loopback_port_preflight()
    if not preflight["available_after_release"]:
        raise OSError("failed to obtain an unused loopback port for tensor parallel workers")
    payload = copy.deepcopy(payload)
    payload["port_preflight"] = preflight
    requested_method = os.environ.get("ECO_TP_START_METHOD", "fork")
    if requested_method not in mp.get_all_start_methods():
        requested_method = "spawn"
    context = mp.get_context(requested_method)
    result_queue = context.Queue()
    processes = [
        context.Process(
            target=_tp_worker,
            args=(rank, world_size, preflight["port"], result_queue, payload),
            daemon=False,
        )
        for rank in range(world_size)
    ]
    for process in processes:
        process.start()
    results: dict[int, dict] = {}
    try:
        for _ in processes:
            packed = result_queue.get(timeout=timeout_seconds)
            result = torch.load(io.BytesIO(packed), map_location="cpu", weights_only=False)
            results[int(result["rank"])] = result
    finally:
        for process in processes:
            process.join(timeout=10)
            if process.is_alive():
                process.terminate()
                process.join()
        result_queue.close()
        result_queue.join_thread()
    errors = [result["error"] for result in results.values() if "error" in result]
    if errors:
        raise RuntimeError("tensor-parallel worker failure:\n" + "\n".join(errors))
    if len(results) != world_size:
        raise RuntimeError(f"expected {world_size} tensor-parallel results, got {len(results)}")
    results[-1] = {"preflight": preflight}
    return results


def assemble_shards(
    shard_values: dict[int, dict[str, torch.Tensor]],
    template_state: dict[str, torch.Tensor],
    world_size: int,
) -> dict[str, torch.Tensor]:
    summary = sharding_summary(template_state, tensor_parallel=True)
    assembled: dict[str, torch.Tensor] = {}
    for key, template in template_state.items():
        values = [shard_values[rank][key] for rank in range(world_size)]
        if key in summary.column_parallel_keys:
            assembled[key] = torch.cat(values, dim=0)
        elif key in summary.row_parallel_keys:
            assembled[key] = torch.cat(values, dim=1)
        else:
            assembled[key] = values[0]
        if tuple(assembled[key].shape) != tuple(template.shape):
            raise ValueError(f"assembled shard shape mismatch for {key}")
    return assembled


def run_tensor_parallel_probe(
    data_dir: str | Path,
    artifact_dir: str | Path,
    initial_checkpoint: dict,
    plan: dict,
    seed: int,
    probe_updates: int = 3,
) -> dict:
    world_size = int(plan["tensor_parallel"])
    run_dir = ensure_dir(Path(artifact_dir) / "tp_probe")
    tokenizer_path = Path(data_dir) / "configs" / "tokenizer_vocab.json"
    payload = {
        "mode": "probe",
        "seed": seed,
        "data_dir": str(data_dir),
        "tokenizer_path": str(tokenizer_path),
        "model_config": initial_checkpoint["model_config"],
        "initial_state": initial_checkpoint["state_dict"],
        "start_update": 0,
        "end_update": probe_updates,
        "probe_updates": probe_updates,
        "run_dir": str(run_dir),
        "init_snapshot_hash": initial_checkpoint["state_hash"],
        "resume": False,
    }
    results = _launch_tp_workers(payload, world_size)
    rank_results = [results[rank] for rank in range(world_size)]
    steps = []
    for step_index in range(len(rank_results[0]["losses"])):
        state_shards = {
            rank: rank_results[rank]["states"][step_index] for rank in range(world_size)
        }
        gradient_shards = {
            rank: rank_results[rank]["gradients"][step_index] for rank in range(world_size)
        }
        assembled_gradients = assemble_shards(
            gradient_shards,
            initial_checkpoint["state_dict"],
            world_size,
        )
        gradient_square = sum(float(value.square().sum()) for value in assembled_gradients.values())
        steps.append(
            {
                "step": step_index,
                "loss_rank0": rank_results[0]["losses"][step_index]["loss"],
                "gradient_norm_assembled": math.sqrt(gradient_square),
                "shard_gradient_norms": {
                    str(rank): math.sqrt(
                        sum(float(value.square().sum()) for value in gradient_shards[rank].values())
                    )
                    for rank in range(world_size)
                },
                "sync_log": rank_results[0]["sync_log"][step_index],
                "shard_state_hashes": {
                    str(rank): tensor_state_hash(state_shards[rank]) for rank in range(world_size)
                },
            }
        )
    report = {
        "mode": "tensor_parallel_probe",
        "world_size": world_size,
        "loopback": results[-1]["preflight"],
        "steps": steps,
        "rank_elapsed_seconds": {
            str(rank): rank_results[rank]["elapsed_seconds"] for rank in range(world_size)
        },
    }
    write_json(Path(artifact_dir) / "tp_gradient_probe.json", report)
    return report


def run_tensor_parallel_training(
    data_dir: str | Path,
    artifact_dir: str | Path,
    initial_checkpoint: dict,
    plans_file: dict,
    plan_name: str,
    seed: int,
    run_id: str | None = None,
    max_updates: int | None = None,
    resume: bool = False,
) -> dict:
    plan = plans_file["plans"][plan_name]
    world_size = int(plan["tensor_parallel"])
    run_id = run_id or f"{plan_name}-seed{seed}"
    run_dir = ensure_dir(Path(artifact_dir) / "runs" / run_id)
    tokenizer = DomainTokenizer.load(Path(data_dir) / "configs" / "tokenizer_vocab.json")
    schedule = load_training_schedule(data_dir)
    record_path = run_dir / "record.json"
    start_update = 0
    existing_record = None
    if resume:
        if not record_path.exists():
            raise FileNotFoundError(f"run record not found for tensor parallel resume: {run_id}")
        existing_record = read_json(record_path)
        if existing_record["init_snapshot_hash"] != initial_checkpoint["state_hash"]:
            raise ValueError("run initial snapshot differs from shared snapshot")
        if existing_record["sample_order_hash"] != schedule["sample_order_hash"]:
            raise ValueError("run sample order differs from shared schedule")
        start_update = len(existing_record["loss_curve"])
    end_update = len(schedule["updates"])
    if max_updates is not None:
        end_update = min(end_update, start_update + max_updates)

    payload = {
        "mode": "train",
        "seed": seed,
        "data_dir": str(data_dir),
        "tokenizer_path": str(Path(data_dir) / "configs" / "tokenizer_vocab.json"),
        "model_config": initial_checkpoint["model_config"],
        "initial_state": initial_checkpoint["state_dict"],
        "start_update": start_update,
        "end_update": end_update,
        "run_dir": str(run_dir),
        "init_snapshot_hash": initial_checkpoint["state_hash"],
        "resume": resume,
    }
    wall_start = time.perf_counter()
    results = _launch_tp_workers(payload, world_size)
    wall_elapsed = time.perf_counter() - wall_start
    rank_results = [results[rank] for rank in range(world_size)]
    rank0 = rank_results[0]
    final_shards = {
        rank: rank_results[rank]["final_state"] for rank in range(world_size)
    }
    final_full_state = assemble_shards(
        final_shards,
        initial_checkpoint["state_dict"],
        world_size,
    )

    full_model = build_model(
        TransformerConfig.from_dict(initial_checkpoint["model_config"]["architecture"])
    )
    load_full_state_into_model(full_model, final_full_state)
    validation_batches, term_batches, _ = build_validation_sets(
        data_dir,
        tokenizer,
        float(initial_checkpoint["model_config"]["training"]["mask_probability"]),
        seed,
    )
    schema = read_json(Path(data_dir) / "configs" / "schema.json")
    validation_metrics = evaluate_model(
        full_model,
        validation_batches,
        term_batches,
        tokenizer,
        set(schema["vegetation_terms"]),
    )

    if existing_record is not None:
        record = existing_record
        if len(record["loss_curve"]) != start_update:
            raise ValueError("existing loss curve does not match resume position")
    else:
        record = {
            "format_version": 1,
            "run_id": run_id,
            "seed": seed,
            "mode": "tensor_parallel_processes",
            "plan_name": plan_name,
            "config_summary": {
                "plan": copy.deepcopy(plan),
                "model": initial_checkpoint["model_config"]["architecture"],
                "training": initial_checkpoint["model_config"]["training"],
                "effective_batch_size": schedule["effective_batch_size"],
                "data_parallel": 1,
                "gradient_accumulation": 1,
                "tensor_parallel": world_size,
            },
            "init_snapshot_hash": initial_checkpoint["state_hash"],
            "sample_order_hash": schedule["sample_order_hash"],
            "tokenizer_vocab_hash": value_hash(tokenizer.vocab),
            "loss_curve": [],
            "gradient_norms": [],
            "gradient_sync_log": [],
            "shard_snapshot_refs": [],
            "weight_snapshot_refs": [],
            "curriculum": schedule["curriculum"],
            "validation_metrics": None,
            "throughput": None,
            "status": "initialized",
            "tp_checkpoint_refs": [],
        }
    record["loss_curve"].extend(rank0["losses"])
    record["gradient_norms"].extend(
        {
            "step": item["step"],
            "gradient_norm": item["gradient_norm"],
            "scope": "assembled_full_parameter_gradient",
            "tensor_parallel_world_size": world_size,
        }
        for item in rank0["losses"]
    )
    record["gradient_sync_log"].extend(rank0["sync_log"])
    for rank in range(world_size):
        for ref in rank_results[rank]["snapshot_refs"]:
            record["shard_snapshot_refs"].append(ref)
    record["tp_checkpoint_refs"].extend(
        rank_results[rank]["checkpoint_ref"] for rank in range(world_size)
    )
    record["loopback_preflight"] = results[-1]["preflight"]
    record["validation_metrics"] = validation_metrics
    record["throughput"] = {
        "wall_elapsed_seconds": wall_elapsed,
        "updates_run": end_update - start_update,
        "samples_seen": sum(
            len(schedule["updates"][index]["samples"])
            for index in range(start_update, end_update)
        ),
        "samples_per_second": (
            sum(len(schedule["updates"][index]["samples"]) for index in range(start_update, end_update))
            / wall_elapsed
            if wall_elapsed > 0
            else 0.0
        ),
        "rank_worker_seconds": {
            str(rank): rank_results[rank]["elapsed_seconds"] for rank in range(world_size)
        },
    }
    record["status"] = "complete" if end_update == len(schedule["updates"]) else "partial"
    record["next_update"] = end_update
    record["final_state_hash"] = tensor_state_hash(final_full_state)
    write_json(record_path, record)
    write_json(
        run_dir / "checkpoint_meta.json",
        {
            "run_id": run_id,
            "next_update": end_update,
            "rank_checkpoints": record["tp_checkpoint_refs"],
            "init_snapshot_hash": initial_checkpoint["state_hash"],
            "sample_order_hash": schedule["sample_order_hash"],
        },
    )
    return record
