from __future__ import annotations

import base64
import json
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .db import ExperimentDB
from .metrics import latency_statistics
from .service import serve_in_background


def _http_json(
    url: str,
    document: dict[str, Any] | None = None,
    *,
    timeout: float = 30.0,
) -> dict[str, Any]:
    data = None
    headers = {"Accept": "application/json"}
    method = "GET"
    if document is not None:
        data = json.dumps(document, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = {"raw": body}
        raise RuntimeError(f"HTTP {exc.code}: {json.dumps(parsed, ensure_ascii=False)}") from exc
    except URLError as exc:
        raise RuntimeError(f"cannot reach inference service: {exc}") from exc


def encode_image_payload(path: str | Path, index: int) -> dict[str, str]:
    data = Path(path).read_bytes()
    return {
        "filename": f"{index:06d}_{Path(path).name}",
        "image_base64": base64.b64encode(data).decode("ascii"),
    }


def run_http_benchmark(
    base_url: str,
    image_paths: list[str],
    *,
    batch_size: int,
    batch_count: int,
    warmup_batches: int = 1,
    pipeline_id: str,
    run_id: str,
    config_id: str,
    model_id: str,
    model_path: str | Path,
    model_size_bytes: int,
    dataset_id: str,
    db: ExperimentDB,
) -> dict[str, Any]:
    if batch_size < 1 or batch_count < 1:
        raise ValueError("batch_size and batch_count must be positive")
    if not image_paths:
        raise ValueError("benchmark requires at least one image")
    if batch_size > len(image_paths):
        raise ValueError("batch_size exceeds available deterministic images")
    endpoint = f"{base_url.rstrip('/')}/v1/infer"
    payloads = [encode_image_payload(path, index) for index, path in enumerate(image_paths)]

    def request_batch(offset: int) -> tuple[float, dict[str, Any]]:
        images = [
            payloads[(offset + index) % len(payloads)] for index in range(batch_size)
        ]
        request_id = uuid.uuid4().hex
        started = time.perf_counter()
        response = _http_json(endpoint, {"request_id": request_id, "images": images})
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if not response.get("ok"):
            raise RuntimeError(f"benchmark request failed: {response}")
        if int(response.get("image_count", -1)) != batch_size:
            raise RuntimeError(
                f"service returned {response.get('image_count')} images for batch {batch_size}"
            )
        return elapsed_ms, response

    for warmup in range(warmup_batches):
        request_batch(warmup * batch_size)

    batch_latencies_ms: list[float] = []
    per_image_latencies_ms: list[float] = []
    details: list[dict[str, Any]] = []
    record_ids: list[int] = []
    total_started = time.perf_counter()
    for batch_index in range(batch_count):
        elapsed_ms, response = request_batch(batch_index * batch_size)
        batch_latencies_ms.append(elapsed_ms)
        per_image_latencies_ms.append(elapsed_ms / batch_size)
        record_ids.extend(
            int(item["record_id"]) for item in response.get("results", [])
        )
        details.append(
            {
                "batch_index": batch_index,
                "batch_id": response.get("batch_id"),
                "batch_size": batch_size,
                "elapsed_ms": elapsed_ms,
                "server_processing_ms": float(response.get("batch_processing_ms", 0.0)),
            }
        )
    total_duration_ms = (time.perf_counter() - total_started) * 1000.0
    stats = latency_statistics(batch_latencies_ms)
    per_image_stats = latency_statistics(per_image_latencies_ms)
    image_count = batch_size * batch_count
    throughput = image_count / (total_duration_ms / 1000.0)
    record = {
        "run_id": run_id,
        "pipeline_id": pipeline_id,
        "config_id": config_id,
        "model_id": model_id,
        "model_path": str(Path(model_path).resolve()),
        "model_size_bytes": int(model_size_bytes),
        "batch_size": batch_size,
        "batch_count": batch_count,
        "image_count": image_count,
        "total_duration_ms": total_duration_ms,
        "throughput_images_per_sec": throughput,
        "latency_mean_ms": stats["mean_ms"],
        "latency_p50_ms": stats["p50_ms"],
        "latency_p95_ms": stats["p95_ms"],
        "latency_p99_ms": stats["p99_ms"],
        "latency_min_ms": stats["min_ms"],
        "latency_max_ms": stats["max_ms"],
        "per_image_latency_p50_ms": per_image_stats["p50_ms"],
        "per_image_latency_p95_ms": per_image_stats["p95_ms"],
        "per_image_latency_p99_ms": per_image_stats["p99_ms"],
        "dataset_id": dataset_id,
        "details_json": json.dumps(
            {
                "warmup_batches": warmup_batches,
                "batch_latencies_ms": batch_latencies_ms,
                "batches": details,
                "record_id_first": record_ids[0] if record_ids else None,
                "record_id_last": record_ids[-1] if record_ids else None,
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
    }
    benchmark_id = db.insert_benchmark(record)
    return {
        "benchmark_id": benchmark_id,
        **record,
        "latency_stats": stats,
        "per_image_latency_stats": per_image_stats,
        "record_ids": record_ids,
    }


def benchmark_model_artifacts(
    artifacts: list[dict[str, Any]],
    image_paths: list[str],
    db: ExperimentDB,
    *,
    pipeline_id: str,
    batch_sizes: list[int] | tuple[int, ...] = (1, 4, 8, 16),
    batch_count: int = 8,
    warmup_batches: int = 1,
    max_batch_size: int = 16,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    run_id = run_id or f"{pipeline_id}-{uuid.uuid4().hex[:10]}"
    results: list[dict[str, Any]] = []
    for artifact in artifacts:
        label = artifact["label"]
        model_path = Path(artifact["model_path"])
        with serve_in_background(
            model_path,
            db.path,
            max_batch_size=max_batch_size,
            num_threads=1,
        ) as info:
            _http_json(f"{info['base_url']}/v1/health")
            service = info["service"]
            for batch_size in batch_sizes:
                config_id = f"{pipeline_id}:bench:{label}:b{batch_size}"
                result = run_http_benchmark(
                    info["base_url"],
                    image_paths,
                    batch_size=batch_size,
                    batch_count=batch_count,
                    warmup_batches=warmup_batches,
                    pipeline_id=pipeline_id,
                    run_id=run_id,
                    config_id=config_id,
                    model_id=service.model_id,
                    model_path=model_path,
                    model_size_bytes=service.model_size_bytes,
                    dataset_id=artifact["dataset_id"],
                    db=db,
                )
                results.append(result)
                print(
                    f"  bench {label:10s} batch={batch_size:2d} "
                    f"throughput={result['throughput_images_per_sec']:.2f} ips "
                    f"p50={result['latency_p50_ms']:.2f} ms"
                )
    return results
