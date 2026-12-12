from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from .inputs import InputBundle, load_bundle
from .kernel import KernelConfig, PaginationKernel
from .ledger import LedgerWriter, RunPaths
from .request_index import RequestSequenceIndex
from .snapshot import SnapshotStore, build_snapshot, ensure_snapshot_indexes
from .trace import write_all_trace_bundles
from .util import append_jsonl, now_iso, peak_rss_mib, percentile, shard_payload


def _clean_runtime_dirs(paths: RunPaths) -> None:
    for directory in (paths.ledgers, paths.results, paths.trace):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True, exist_ok=True)


def _write_normalized_inputs(paths: RunPaths, bundle: InputBundle, requests: list[Any], events: list[dict[str, Any]]) -> None:
    normalized_requests = []
    for request in requests:
        normalized_requests.append({
            "request_id": request.request_id,
            "station_ids": request.station_ids,
            "channels": request.channels,
            "start_ts": request.start_ts,
            "end_ts": request.end_ts,
            "kinds": request.kinds,
            "page_size": request.page_size,
            "memory_limit_bytes": request.memory_limit_bytes,
            "max_inflight_shards": request.max_inflight_shards,
            "retained_shard_limit": request.retained_shard_limit,
            "seed": request.seed,
        })
    (paths.root / "normalized_requests.json").write_text(
        json.dumps(normalized_requests, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with (paths.root / "normalized_events.jsonl").open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")
    discovery = {
        "root": str(bundle.root),
        "observation_paths": [str(path) for path in bundle.observation_paths],
        "threshold_paths": [str(path) for path in bundle.threshold_paths],
        "request_paths": [str(path) for path in bundle.request_paths],
        "event_paths": [str(path) for path in bundle.event_paths],
        "manifest_path": str(bundle.manifest_path) if bundle.manifest_path else None,
        "discovered_at": now_iso(),
    }
    (paths.root / "input_discovery.json").write_text(json.dumps(discovery, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def measure_request_pull_latency(
    store: SnapshotStore,
    requests: list[Any],
    request_index: RequestSequenceIndex | None = None,
) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    for request in requests:
        plan = store.plan(request)
        started = time.perf_counter()
        record_count = 0
        payload_bytes = 0
        shard_count = 0
        if request_index is not None:
            for shard_index in range(plan.total_shards):
                records = request_index.fetch_shard_records(request, shard_index, store)
                shard_count += 1
                payload = shard_payload(records)
                record_count += len(records)
                payload_bytes += len(payload)
        else:
            for shard_index, records in store.iter_keyset_shards(request):
                shard_count += 1
                payload = shard_payload(records)
                record_count += len(records)
                payload_bytes += len(payload)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        samples.append({
            "request_id": request.request_id,
            "latency_ms": round(elapsed_ms, 3),
            "shard_count": shard_count or plan.total_shards,
            "hit_record_count": plan.hit_count,
            "materialized_record_count": record_count,
            "payload_bytes": payload_bytes,
        })
    return samples


def measure_shard_pull_latency(
    store: SnapshotStore,
    requests: list[Any],
    request_index: RequestSequenceIndex | None = None,
    *,
    max_samples_per_request: int | None = None,
) -> dict[str, Any]:
    samples: list[dict[str, Any]] = []
    for request in requests:
        plan = store.plan(request)
        indices = range(plan.total_shards)
        for shard_index in indices:
            started = time.perf_counter()
            if request_index is not None:
                records = request_index.fetch_shard_records(request, shard_index, store)
            else:
                records = store.fetch_shard(request, shard_index, plan)
            payload = shard_payload(records)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            samples.append({
                "request_id": request.request_id,
                "shard_index": shard_index,
                "latency_ms": round(elapsed_ms, 3),
                "record_count": len(records),
                "payload_bytes": len(payload),
            })
    values = [float(row["latency_ms"]) for row in samples]
    return {
        "samples": len(values),
        "p50_ms": round(percentile(values, 50), 3),
        "p95_ms": round(percentile(values, 95), 3),
        "p99_ms": round(percentile(values, 99), 3),
        "max_ms": round(max(values), 3) if values else 0.0,
        "sample_rows": samples,
    }


def run_pipeline(
    input_dir: str | Path,
    output_dir: str | Path,
    *,
    profile: str = "standard",
    snapshot_path: str | Path | None = None,
    clean: bool = True,
    latency_probe: bool = True,
) -> dict[str, Any]:
    started_wall = now_iso()
    started_perf = time.perf_counter()
    bundle, thresholds, requests, events = load_bundle(input_dir)
    paths = RunPaths(output_dir)
    if clean:
        _clean_runtime_dirs(paths)

    if snapshot_path is not None and Path(snapshot_path).exists():
        db_path = Path(snapshot_path)
        snapshot_source = "provided"
    elif (bundle.root / "snapshot.sqlite3").exists():
        db_path = bundle.root / "snapshot.sqlite3"
        snapshot_source = "dataset"
    else:
        db_path = paths.snapshot_dir / "buoy_snapshot.sqlite3"
        snapshot_source = "built"
        build_snapshot(bundle.observation_paths, db_path, thresholds, source_root=bundle.root)

    _write_normalized_inputs(paths, bundle, requests, events)
    config = KernelConfig(cache_unacked_payloads=(profile != "compact"), profile=profile)
    ensure_snapshot_indexes(db_path)
    request_index = RequestSequenceIndex(paths.snapshot_dir / "request_index.sqlite3")
    with SnapshotStore(db_path) as store, LedgerWriter(paths) as ledger:
        kernel = PaginationKernel(
            paths, store, requests, config=config, ledger=ledger, request_index=request_index,
        )
        kernel.register_requests()
        kernel.run_events(events)
        retention_peak = kernel.accountant.peak_global_bytes
        cap_sum = kernel.accountant.cap_sum
        latency_samples = measure_request_pull_latency(store, requests, request_index) if latency_probe else []
        if latency_samples:
            append_jsonl(paths.ledger_path("latency_samples"), latency_samples)
        shard_latency_report = measure_shard_pull_latency(store, requests, request_index) if latency_probe else {
            "samples": 0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0,
        }
        shard_sample_rows = shard_latency_report.pop("sample_rows", [])
        if shard_sample_rows:
            append_jsonl(paths.root / "shard_latency_samples.jsonl", shard_sample_rows)
        snapshot_meta = {key: store.meta(key) for key in ("record_count", "hit_count", "source_root")}
        trace_files = write_all_trace_bundles(paths.root)
    request_index.close()

    latencies = [float(row["latency_ms"]) for row in latency_samples]
    ledger_counts: dict[str, int] = {}
    for name in (
        "request_plans", "lifecycle", "cursor_updates", "delivery_attempts", "acknowledgements",
        "shard_summaries", "connection_ledger", "resume_points", "drop_decisions", "quota_events",
        "retention_timeline", "abandonments", "request_accounts", "occupancy_snapshots", "latency_samples",
    ):
        ledger_path = paths.ledger_path(name)
        if ledger_path.exists():
            with ledger_path.open("r", encoding="utf-8") as handle:
                ledger_counts[name] = sum(1 for _ in handle)
        else:
            ledger_counts[name] = 0

    status_counts: dict[str, int] = {}
    for request in requests:
        pass
    account_path = paths.ledger_path("request_accounts")
    accounts = [json.loads(line) for line in account_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for account in accounts:
        status_counts[account["status"]] = status_counts.get(account["status"], 0) + 1

    elapsed_seconds = time.perf_counter() - started_perf
    summary = {
        "run_id": Path(output_dir).name,
        "started_at": started_wall,
        "finished_at": now_iso(),
        "profile": profile,
        "input_dir": str(bundle.root),
        "output_dir": str(paths.root),
        "snapshot": {
            "path": str(db_path),
            "source": snapshot_source,
            "bytes": db_path.stat().st_size if db_path.exists() else 0,
            **snapshot_meta,
        },
        "input_counts": {
            "observation_files": len(bundle.observation_paths),
            "threshold_files": len(bundle.threshold_paths),
            "request_files": len(bundle.request_paths),
            "event_files": len(bundle.event_paths),
            "requests": len(requests),
            "events": len(events),
            "thresholds": len(thresholds),
        },
        "status_counts": status_counts,
        "ledger_counts": ledger_counts,
        "latency": {
            "samples": len(latencies),
            "p50_ms": round(percentile(latencies, 50), 3),
            "p95_ms": round(percentile(latencies, 95), 3),
            "p99_ms": round(percentile(latencies, 99), 3),
            "max_ms": round(max(latencies), 3) if latencies else 0.0,
            "samples_by_request": latency_samples,
        },
        "shard_latency": shard_latency_report,
        "retention": {
            "peak_global_retained_bytes": retention_peak,
            "declared_cap_sum_bytes": cap_sum,
            "peak_ratio_to_cap_sum": round(retention_peak / max(1, cap_sum), 6),
            "compact_target_ratio": 0.75 if profile == "compact" else None,
        },
        "resources": {"peak_rss_mib": round(peak_rss_mib(), 3), "elapsed_seconds": round(elapsed_seconds, 3)},
        "trace_files": trace_files,
    }
    (paths.root / "run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary
