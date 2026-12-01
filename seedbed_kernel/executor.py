"""Compressed and uncompressed reference execution paths."""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any

from .aggregation import aggregate_records
from .compression import compress_bytes, decompress_bytes
from .models import KernelConfig, MonitoringRecord, PartitionKey, QueryRequest
from .partitioning import partition_key_for
from .planner import PartitionDecision
from .serialization import deserialize_records, serialize_records, sha256_hex, split_ndjson_blocks


@dataclass(slots=True)
class ExecutionResult:
    aggregates: list[dict[str, Any]]
    decoded_by_partition: dict[PartitionKey, list[MonitoringRecord]]
    partitions: list[dict[str, Any]]
    metrics: dict[str, Any]


def _partition_metric_record(
    key: PartitionKey,
    query: QueryRequest,
    records: list[MonitoringRecord],
    *,
    raw_bytes: int,
    compressed_bytes: int,
    block_count: int,
    cpu_ms: float,
    wall_ms: float,
    decision: PartitionDecision | None,
    bandwidth_bits_per_second: float,
) -> dict[str, Any]:
    ratio = raw_bytes / compressed_bytes if compressed_bytes else 0.0
    transfer_ms = (
        compressed_bytes * 8.0 / bandwidth_bits_per_second
    ) * 1000.0
    wall_seconds = wall_ms / 1000.0
    effective_seconds = wall_seconds + transfer_ms / 1000.0
    return {
        "partition_id": key.partition_id,
        "pool_id": key.pool_id,
        "window_start": key.window_start,
        "window_end": key.window_start + query.window_seconds,
        "record_count": len(records),
        "raw_bytes": raw_bytes,
        "compressed_bytes": compressed_bytes,
        "block_count": block_count,
        "compression_ratio": ratio,
        "codec_cpu_ms": cpu_ms,
        "wall_ms": wall_ms,
        "transfer_ms_estimated": transfer_ms,
        "throughput_records_per_second": (
            len(records) / wall_seconds if wall_seconds else 0.0
        ),
        "effective_throughput_records_per_second": (
            len(records) / effective_seconds if effective_seconds else 0.0
        ),
        "payload_verified": True,
        "algorithm": decision.algorithm if decision else "store",
        "block_size": decision.block_size if decision else 0,
        "decision": decision.to_dict() if decision else None,
    }
def execute_compressed(
    partitions: dict[PartitionKey, list[MonitoringRecord]],
    decisions: dict[PartitionKey, PartitionDecision],
    query: QueryRequest,
    config: KernelConfig,
) -> ExecutionResult:
    decoded_by_partition: dict[PartitionKey, list[MonitoringRecord]] = {}
    partition_metrics: list[dict[str, Any]] = []
    all_decoded: list[MonitoringRecord] = []

    started_wall = time.perf_counter_ns()
    started_cpu = time.process_time_ns()
    for key in sorted(partitions, key=lambda item: (item.pool_id, item.window_start)):
        records = partitions[key]
        decision = decisions[key]
        raw = serialize_records(records)
        blocks = split_ndjson_blocks(raw, decision.block_size)
        compressed_bytes = 0
        decode_started = time.perf_counter_ns()
        decode_cpu_started = time.process_time_ns()
        restored_parts: list[bytes] = []
        for block_number, block in enumerate(blocks, start=1):
            compressed = compress_bytes(block, decision.algorithm)
            if not compressed and block:
                raise RuntimeError(f"empty compressed block for {key.partition_id}")
            restored = decompress_bytes(compressed, decision.algorithm)
            if restored != block:
                raise RuntimeError(
                    f"lossless verification failed for {key.partition_id} "
                    f"block {block_number}"
                )
            compressed_bytes += len(compressed)
            restored_parts.append(restored)
        decode_ms = (time.perf_counter_ns() - decode_started) / 1_000_000.0
        codec_cpu_ms = (
            time.process_time_ns() - decode_cpu_started
        ) / 1_000_000.0
        restored_raw = b"".join(restored_parts)
        restored_records = deserialize_records(restored_raw)
        for record in restored_records:
            if not query.contains(record) or partition_key_for(record, query) != key:
                raise RuntimeError(
                    f"record {record.record_id} changed partition key after "
                    f"compression/decompression (expected {key.partition_id})"
                )
        if sha256_hex(restored_raw) != sha256_hex(raw):
            raise RuntimeError(f"partition byte hash mismatch for {key.partition_id}")
        decoded_by_partition[key] = restored_records
        all_decoded.extend(restored_records)
        ratio = len(raw) / compressed_bytes if compressed_bytes else 0.0
        metric_record = _partition_metric_record(
            key,
            query,
            records,
            raw_bytes=len(raw),
            compressed_bytes=compressed_bytes,
            block_count=len(blocks),
            cpu_ms=codec_cpu_ms,
            wall_ms=decode_ms,
            decision=decision,
            bandwidth_bits_per_second=config.bandwidth_bits_per_second,
        )
        metric_record["compression_ratio"] = ratio
        metric_record["projected_cpu_ms"] = decision.estimate.estimated_cpu_ms
        metric_record["projected_compression_ratio"] = (
            decision.estimate.compression_ratio
        )
        partition_metrics.append(metric_record)

    aggregates = aggregate_records(all_decoded, query)
    wall_ns = time.perf_counter_ns() - started_wall
    cpu_ns = time.process_time_ns() - started_cpu
    total_raw = sum(item["raw_bytes"] for item in partition_metrics)
    total_compressed = sum(item["compressed_bytes"] for item in partition_metrics)
    total_records = sum(item["record_count"] for item in partition_metrics)
    total_transfer_ms = sum(
        item["transfer_ms_estimated"] for item in partition_metrics
    )
    wall_seconds = wall_ns / 1_000_000_000.0
    cpu_seconds = cpu_ns / 1_000_000_000.0
    effective_seconds = wall_seconds + total_transfer_ms / 1000.0
    metrics = {
        "record_count": total_records,
        "raw_bytes": total_raw,
        "compressed_bytes": total_compressed,
        "compression_ratio": total_raw / total_compressed if total_compressed else 0.0,
        "wall_seconds": wall_seconds,
        "cpu_seconds": cpu_seconds,
        "cpu_ms": cpu_seconds * 1000.0,
        "cpu_utilization_percent": (
            cpu_seconds / wall_seconds * 100.0 if wall_seconds else 0.0
        ),
        "throughput_records_per_second": (
            total_records / wall_seconds if wall_seconds else 0.0
        ),
        "transfer_seconds_estimated": total_transfer_ms / 1000.0,
        "effective_seconds": effective_seconds,
        "effective_throughput_records_per_second": (
            total_records / effective_seconds if effective_seconds else 0.0
        ),
    }
    return ExecutionResult(
        aggregates=aggregates,
        decoded_by_partition=decoded_by_partition,
        partitions=partition_metrics,
        metrics=metrics,
    )


def execute_reference(
    partitions: dict[PartitionKey, list[MonitoringRecord]],
    query: QueryRequest,
) -> ExecutionResult:
    """Independent uncompressed path: serialize, transport bytes, deserialize."""

    decoded_by_partition: dict[PartitionKey, list[MonitoringRecord]] = {}
    partition_metrics: list[dict[str, Any]] = []
    all_decoded: list[MonitoringRecord] = []
    started_wall = time.perf_counter_ns()
    started_cpu = time.process_time_ns()
    for key in sorted(partitions, key=lambda item: (item.pool_id, item.window_start)):
        records = partitions[key]
        raw = serialize_records(records)
        transported = bytes(raw)
        restored = deserialize_records(transported)
        decoded_by_partition[key] = restored
        all_decoded.extend(restored)
        partition_metrics.append(
            {
                "partition_id": key.partition_id,
                "pool_id": key.pool_id,
                "window_start": key.window_start,
                "window_end": key.window_start + query.window_seconds,
                "record_count": len(records),
                "raw_bytes": len(raw),
                "compressed_bytes": len(transported),
                "block_count": 1,
                "compression_ratio": 1.0 if raw else 0.0,
                "algorithm": "uncompressed-reference",
                "block_size": len(raw),
            }
        )
    aggregates = aggregate_records(all_decoded, query)
    wall_ns = time.perf_counter_ns() - started_wall
    cpu_ns = time.process_time_ns() - started_cpu
    wall_seconds = wall_ns / 1_000_000_000.0
    cpu_seconds = cpu_ns / 1_000_000_000.0
    total_bytes = sum(item["raw_bytes"] for item in partition_metrics)
    total_records = sum(item["record_count"] for item in partition_metrics)
    metrics = {
        "record_count": total_records,
        "raw_bytes": total_bytes,
        "compressed_bytes": total_bytes,
        "compression_ratio": 1.0,
        "wall_seconds": wall_seconds,
        "cpu_seconds": cpu_seconds,
        "cpu_ms": cpu_seconds * 1000.0,
        "throughput_records_per_second": (
            total_records / wall_seconds if wall_seconds else 0.0
        ),
    }
    return ExecutionResult(
        aggregates=aggregates,
        decoded_by_partition=decoded_by_partition,
        partitions=partition_metrics,
        metrics=metrics,
    )
