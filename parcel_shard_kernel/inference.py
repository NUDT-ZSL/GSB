from __future__ import annotations

import multiprocessing as mp
import os
import statistics
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch

from .accounting import (
    build_account_rows,
    load_reference,
    summarize_account,
    write_account_outputs,
    write_result_jsonl,
)
from .memory import (
    TreeMemoryMonitor,
    current_process_peak_rss_bytes,
    read_tree_memory,
    read_process_memory,
)
from . import DEFAULT_MODEL_FILE
from .model import ParcelRouteCNN, load_model_checkpoint
from .preprocess import predict_probabilities
from .sharding import (
    assert_snapshot_compatible,
    build_snapshot,
    load_shard_declaration,
    manifest_fingerprint,
    plan_shards,
    reassemble_state_dict,
)
from .utils import ensure_dir, read_json, sha256_file, write_json


def reference_output_dir(root: str | Path, batch: str) -> Path:
    return Path(root) / "runs" / "reference" / batch


def run_reference(
    root: str | Path,
    batch: str,
    threads: int = 1,
    timing_repeats: int = 1,
) -> dict[str, Any]:
    root = Path(root)
    batch_dir = root / "data" / batch
    manifest = read_json(batch_dir / "manifest.json")
    output_dir = ensure_dir(reference_output_dir(root, batch))
    model_path = root / "models" / DEFAULT_MODEL_FILE

    monitor = TreeMemoryMonitor(interval_seconds=0.05)
    monitor.start()
    started = time.perf_counter()
    model, checkpoint = load_model_checkpoint(model_path, threads=threads)
    load_seconds = time.perf_counter() - started
    model_meta_path = root / "models" / "model_meta.json"
    model_meta = read_json(model_meta_path) if model_meta_path.exists() else {}

    samples = sorted(
        manifest["samples"],
        key=lambda sample: (int(sample["delivery_order"]), sample["sample_id"]),
    )
    records: list[dict[str, Any]] = []
    probability_rows: list[np.ndarray] = []
    inference_started = time.perf_counter()
    for sample in samples:
        image_path = batch_dir / sample["image"]
        probabilities = predict_probabilities(
            model,
            image_path,
            target_size=int(checkpoint.get("target_size", 64)),
        )
        predicted_label = int(np.argmax(probabilities))
        confidence = float(probabilities[predicted_label])
        probability_rows.append(probabilities)
        records.append(
            {
                "sample_id": sample["sample_id"],
                "barcode": sample["barcode"],
                "input_route_label": int(sample["route_label"]),
                "reference_route_label": predicted_label,
                "confidence": confidence,
                "probabilities": [float(value) for value in probabilities],
                "delivery_order": int(sample["delivery_order"]),
                "aspect_bucket": sample.get("aspect_bucket", ""),
            }
        )
    inference_seconds = time.perf_counter() - inference_started
    wall_seconds = time.perf_counter() - started
    memory_peaks = monitor.stop()

    pass_seconds = [inference_seconds]
    target_size = int(checkpoint.get("target_size", 64))
    for _ in range(max(0, timing_repeats - 1)):
        repeat_started = time.perf_counter()
        for sample in samples:
            predict_probabilities(model, batch_dir / sample["image"], target_size)
        pass_seconds.append(time.perf_counter() - repeat_started)
    benchmark_wall_seconds = statistics.median(pass_seconds)

    result_path = output_dir / "reference.jsonl"
    write_result_jsonl(result_path, records)
    probability_array = np.asarray(probability_rows, dtype=np.float32)
    np.save(output_dir / "reference_probabilities.npy", probability_array)
    write_json(
        output_dir / "reference_sample_ids.json",
        [record["sample_id"] for record in records],
    )

    input_labels = np.asarray([int(sample["route_label"]) for sample in samples], dtype=np.int64)
    predicted_labels = np.asarray([record["reference_route_label"] for record in records], dtype=np.int64)
    metrics = {
        "batch": batch,
        "sample_count": len(records),
        "wall_seconds": wall_seconds,
        "benchmark_wall_seconds": benchmark_wall_seconds,
        "inference_pass_seconds": pass_seconds,
        "timing_repeats": len(pass_seconds),
        "model_load_seconds": load_seconds,
        "inference_seconds": inference_seconds,
        "threads": int(threads),
        "cpu_count": int(os.cpu_count() or 1),
        "peak_rss_bytes": current_process_peak_rss_bytes(),
        "peak_pss_bytes": memory_peaks["tree_pss_peak_bytes"],
        "tree_rss_peak_bytes": memory_peaks["tree_rss_peak_bytes"],
        "model_file_sha256": model_meta.get("model_file_sha256") or sha256_file(model_path),
        "state_dict_sha256": model_meta.get("state_dict_sha256"),
        "manifest_fingerprint": manifest_fingerprint(manifest),
        "route_accuracy_against_manifest": float((predicted_labels == input_labels).mean()),
    }
    write_json(output_dir / "reference_metrics.json", metrics)
    write_json(output_dir / "reference_summary.json", {"records": len(records), "metrics": metrics})
    print(
        f"[reference] {batch}: n={len(records)} wall={wall_seconds:.3f}s "
        f"accuracy={metrics['route_accuracy_against_manifest']:.6f}",
        flush=True,
    )
    return metrics


def shard_worker(payload: dict[str, Any]) -> dict[str, Any]:
    root = Path(payload["root"])
    batch = payload["batch"]
    config = payload["config"]
    plan = payload["shard_plan"]
    declaration = payload["shard_declaration"]
    model_meta = payload.get("model_meta") or {}
    target_size = int(model_meta.get("target_size", 64))
    threads = int(config.get("worker_threads", 1))
    torch.set_num_threads(threads)

    batch_dir = root / "data" / batch
    manifest = read_json(batch_dir / "manifest.json")
    samples_by_id = {sample["sample_id"]: sample for sample in manifest["samples"]}

    setup_started = time.perf_counter()
    state_dict = reassemble_state_dict(root, declaration)
    model = ParcelRouteCNN(
        n_classes=int(model_meta.get("n_classes", manifest.get("route_count", 6))),
        channels=tuple(int(value) for value in model_meta.get("channels", (48, 96, 192, 192))),
    )
    model.load_state_dict(state_dict)
    model.eval()
    setup_seconds = time.perf_counter() - setup_started

    inference_started = time.perf_counter()
    records: list[dict[str, Any]] = []
    for intra_index, sample_id in enumerate(plan["sample_ids"]):
        sample = samples_by_id[sample_id]
        probabilities = predict_probabilities(model, batch_dir / sample["image"], target_size)
        predicted_label = int(np.argmax(probabilities))
        confidence = float(probabilities[predicted_label])
        records.append(
            {
                "sample_id": sample_id,
                "barcode": sample["barcode"],
                "route_label": predicted_label,
                "confidence": confidence,
                "probabilities": [float(value) for value in probabilities],
                "shard_id": int(plan["shard_id"]),
                "intra_shard_index": int(intra_index),
            }
        )
    inference_seconds = time.perf_counter() - inference_started
    memory = read_process_memory(os.getpid())
    memory["peak_rss_bytes"] = current_process_peak_rss_bytes()
    return {
        "shard_id": int(plan["shard_id"]),
        "record_count": len(records),
        "setup_seconds": setup_seconds,
        "inference_seconds": inference_seconds,
        "memory": memory,
        "records": records,
    }


def run_shard_config(
    root: str | Path,
    batch: str,
    config: dict[str, Any],
    run_dir: str | Path | None = None,
    start_method: str = "fork",
) -> dict[str, Any]:
    root = Path(root)
    batch_dir = root / "data" / batch
    manifest = read_json(batch_dir / "manifest.json")
    shard_count = int(config["shard_count"])
    declaration = load_shard_declaration(root, shard_count)
    model_meta_path = root / "models" / "model_meta.json"
    model_meta = read_json(model_meta_path) if model_meta_path.exists() else {}

    delivery_strategy = str(config.get("delivery_strategy", "shuffle"))
    delivery_seed = int(config.get("delivery_seed", 20261209))
    intra_strategy = str(config.get("intra_strategy", "reverse"))
    intra_seed = int(config.get("intra_seed", 41027))

    delivery_order_ids, shard_plans = plan_shards(
        manifest,
        shard_count,
        delivery_strategy,
        delivery_seed,
        intra_strategy,
        intra_seed,
    )

    if run_dir is None:
        run_id = config.get("run_id") or time.strftime(f"{batch}-n{shard_count}-%Y%m%dT%H%M%S")
        run_dir = root / "runs" / batch / "manual" / run_id
    run_dir = ensure_dir(run_dir)
    run_id = str(config.get("run_id") or run_dir.name)
    snapshot = build_snapshot(
        run_id=run_id,
        root=root,
        batch_name=batch,
        manifest=manifest,
        declaration=declaration,
        delivery_strategy=delivery_strategy,
        delivery_seed=delivery_seed,
        intra_strategy=intra_strategy,
        intra_seed=intra_seed,
        delivery_order_ids=delivery_order_ids,
        shard_plans=shard_plans,
        model_info=model_meta,
    )
    assert_snapshot_compatible(snapshot, manifest, declaration)
    write_json(run_dir / "snapshot.json", snapshot)

    payloads = [
        {
            "root": str(root),
            "batch": batch,
            "config": config,
            "shard_plan": plan,
            "shard_declaration": declaration,
            "model_meta": model_meta,
        }
        for plan in shard_plans
    ]

    monitor = TreeMemoryMonitor(interval_seconds=0.05)
    monitor.start()
    started = time.perf_counter()
    context = mp.get_context(start_method)
    pool = context.Pool(processes=shard_count)
    try:
        worker_results = pool.map(shard_worker, payloads)
        settled_memory = read_tree_memory()
        monitor.sample_once()
        pool.close()
        pool.join()
    except BaseException:
        pool.terminate()
        pool.join()
        raise
    wall_seconds = time.perf_counter() - started
    memory_peaks = monitor.stop()

    measured_by_id: dict[str, dict[str, Any]] = {}
    all_records: list[dict[str, Any]] = []
    worker_memories: list[dict[str, Any]] = []
    setup_max = 0.0
    inference_max = 0.0
    for worker_result in worker_results:
        worker_memories.append(worker_result["memory"])
        setup_max = max(setup_max, float(worker_result["setup_seconds"]))
        inference_max = max(inference_max, float(worker_result["inference_seconds"]))
        for record in worker_result["records"]:
            if record["sample_id"] in measured_by_id:
                raise RuntimeError(f"duplicate sample output in shard run: {record['sample_id']}")
            measured_by_id[record["sample_id"]] = record
            all_records.append(record)

    if set(measured_by_id) != {sample["sample_id"] for sample in manifest["samples"]}:
        missing = set(manifest["samples"]) - set(measured_by_id)
        extra = set(measured_by_id) - {sample["sample_id"] for sample in manifest["samples"]}
        raise RuntimeError(f"sample coverage mismatch missing={sorted(missing)[:5]} extra={sorted(extra)[:5]}")

    write_result_jsonl(run_dir / "sample_results.jsonl", all_records)
    reference_by_id = load_reference(reference_output_dir(root, batch))
    rows = build_account_rows(manifest, measured_by_id, reference_by_id)
    summary = summarize_account(rows, shard_count)
    artifact_paths = write_account_outputs(run_dir, rows, summary)

    coordinator_peak_rss = current_process_peak_rss_bytes()
    worker_peak_rss = max(int(memory["peak_rss_bytes"]) for memory in worker_memories)
    memory = {
        **memory_peaks,
        "tree_pss_settled_bytes": int(settled_memory["pss_bytes"]),
        "tree_rss_settled_bytes": int(settled_memory["rss_bytes"]),
        "coordinator_peak_rss_bytes": coordinator_peak_rss,
        "worker_peak_rss_bytes": worker_peak_rss,
        "max_process_peak_rss_bytes": max(coordinator_peak_rss, worker_peak_rss),
        "expected_worker_count": shard_count,
        "worker_memory": worker_memories,
    }
    report = {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "batch": batch,
        "config": config,
        "snapshot_path": str(run_dir / "snapshot.json"),
        "reference_dir": str(reference_output_dir(root, batch)),
        "wall_seconds": wall_seconds,
        "worker_setup_seconds_max": setup_max,
        "worker_inference_seconds_max": inference_max,
        "memory": memory,
        "account_summary": summary,
        "artifacts": {key: str(value) for key, value in artifact_paths.items()},
        "results_path": str(run_dir / "sample_results.jsonl"),
        "pass": bool(summary["pass"]),
    }
    write_json(run_dir / "run_report.json", report)
    print(
        f"[shard] {batch} n={shard_count} {config.get('delivery_strategy')}/"
        f"{config.get('intra_strategy')} wall={wall_seconds:.3f}s "
        f"max_rel={summary['max_relative_confidence_error']:.3e} "
        f"p99={summary['p99_relative_confidence_error']:.3e} pass={summary['pass']}",
        flush=True,
    )
    return report
