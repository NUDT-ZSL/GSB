"""End-to-end kernel orchestration and acceptance metrics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import time
from typing import Any, Iterable

from .aggregation import aggregate_records
from .consistency import check_consistency
from .executor import ExecutionResult, execute_compressed, execute_reference
from .generator import generate_dataset
from .models import Dataset, KernelConfig, MonitoringRecord, PartitionKey, QueryRequest
from .partitioning import partition_records, partition_stats
from .planner import PartitionDecision, plan_partitions
from .serialization import canonical_json, serialize_records, sha256_hex


@dataclass(slots=True)
class KernelRun:
    report: dict[str, Any]
    records: tuple[MonitoringRecord, ...]
    partitions: dict[PartitionKey, list[MonitoringRecord]]
    stats_by_key: dict[PartitionKey, dict[str, Any]]
    decisions: dict[PartitionKey, PartitionDecision]
    execution: ExecutionResult
    reference: ExecutionResult
    consistency: dict[str, Any]


def run_kernel(
    dataset: Dataset | None = None,
    config: KernelConfig | None = None,
    *,
    records: Iterable[MonitoringRecord] | None = None,
    query: QueryRequest | None = None,
    run_label: str | None = None,
) -> dict[str, Any]:
    """Run one full compressed query and return its JSON-compatible report."""

    if dataset is None and (records is None or query is None):
        raise ValueError("provide a Dataset or both records and query")
    effective_query = query if query is not None else dataset.query
    effective_records = (
        tuple(records)
        if records is not None
        else (dataset.records if dataset is not None else ())
    )
    return run_kernel_detailed(
        effective_records,
        effective_query,
        config or KernelConfig(),
        run_label=run_label,
        seed=dataset.seed if dataset is not None else 0,
        scenario=dataset.scenario if dataset is not None else "custom",
    ).report


def run_kernel_detailed(
    records: Iterable[MonitoringRecord],
    query: QueryRequest,
    config: KernelConfig,
    *,
    run_label: str | None = None,
    run_kind: str = "full",
    seed: int = 0,
    scenario: str = "custom",
) -> KernelRun:
    record_tuple = tuple(records)
    partitions, unassigned = partition_records(record_tuple, query)
    stats_by_key = {
        key: partition_stats(partition_records)
        for key, partition_records in partitions.items()
    }

    planning_started_cpu = time.process_time_ns()
    decisions = plan_partitions(partitions, stats_by_key, config)
    planning_cpu_ms = (
        time.process_time_ns() - planning_started_cpu
    ) / 1_000_000.0

    execution = execute_compressed(partitions, decisions, query, config)
    reference = execute_reference(partitions, query)
    consistency = check_consistency(
        execution.aggregates, reference.aggregates, query.query_id
    )

    assigned_count = sum(len(items) for items in partitions.values())
    input_count = len(record_tuple)
    assignment_consistent = assigned_count + len(unassigned) == input_count
    partition_metrics_by_key = {
        (item["pool_id"], int(item["window_start"])): item
        for item in execution.partitions
    }
    mismatch_partition_ids = {
        partition_id
        for mismatch in consistency["mismatches"]
        for partition_id in mismatch.get("source_partitions", [])
    }

    partition_reports: list[dict[str, Any]] = []
    for key in sorted(partitions, key=lambda item: (item.pool_id, item.window_start)):
        stats = stats_by_key[key]
        decision = decisions[key]
        execution_metric = partition_metrics_by_key[(key.pool_id, key.window_start)]
        reasons: list[str] = []
        if execution_metric["compression_ratio"] + 1e-12 < config.min_compression_ratio:
            reasons.append("compression_ratio_below_target")
        if decision.budget_plan_status.startswith("cpu_budget"):
            reasons.append("cpu_budget_share_infeasible")
        if key.partition_id in mismatch_partition_ids:
            reasons.append("aggregation_mismatch")
        partition_reports.append(
            {
                "partition_id": key.partition_id,
                "pool_id": key.pool_id,
                "window_start": key.window_start,
                "window_end": key.window_start + query.window_seconds,
                "record_count": len(partitions[key]),
                "record_ids": [record.record_id for record in partitions[key]],
                "stats": stats,
                "decision": decision.to_dict(),
                "execution": execution_metric,
                "status": "ok" if not reasons else "not_met",
                "reasons": reasons,
            }
        )

    cpu_within_budget = execution.metrics["cpu_ms"] <= config.cpu_budget_ms + 1e-9
    if not cpu_within_budget:
        for item in partition_reports:
            item["reasons"].append("global_cpu_budget_exceeded")
            item["status"] = "not_met"

    overall_ratio_met = (
        execution.metrics["compression_ratio"] + 1e-12
        >= config.min_compression_ratio
    )
    effective_throughput = execution.metrics[
        "effective_throughput_records_per_second"
    ]
    throughput_met = (
        config.min_throughput_rps <= 0
        or effective_throughput + 1e-9 >= config.min_throughput_rps
    )
    all_partitions_ok = all(item["status"] == "ok" for item in partition_reports)
    performance_passed = (
        cpu_within_budget
        and overall_ratio_met
        and throughput_met
        and all_partitions_ok
    )
    passed = consistency["passed"] and performance_passed

    unmet_partitions = [
        {
            "partition_id": item["partition_id"],
            "reasons": list(item["reasons"]),
        }
        for item in partition_reports
        if item["reasons"]
    ]
    consumed = execution.metrics["cpu_ms"]
    budget = {
        "cpu_budget_ms": config.cpu_budget_ms,
        "planning_cpu_ms": planning_cpu_ms,
        "codec_cpu_ms": sum(
            item["codec_cpu_ms"] for item in execution.partitions
        ),
        "pipeline_cpu_ms": consumed,
        "margin_ms": config.cpu_budget_ms - consumed,
        "utilization_percent": (
            consumed / config.cpu_budget_ms * 100.0
            if config.cpu_budget_ms > 0
            else 0.0
        ),
        "within_budget": cpu_within_budget,
        "planned_codec_cpu_ms": sum(
            decision.estimate.estimated_cpu_ms
            for decision in decisions.values()
        ),
        "unmet_partitions": unmet_partitions,
    }
    throughput = {
        "record_count": execution.metrics["record_count"],
        "raw_bytes": execution.metrics["raw_bytes"],
        "compressed_bytes": execution.metrics["compressed_bytes"],
        "compression_ratio": execution.metrics["compression_ratio"],
        "compression_ratio_target": config.min_compression_ratio,
        "compression_ratio_target_met": overall_ratio_met,
        "wall_seconds": execution.metrics["wall_seconds"],
        "cpu_seconds": execution.metrics["cpu_seconds"],
        "cpu_utilization_percent": execution.metrics[
            "cpu_utilization_percent"
        ],
        "throughput_records_per_second": execution.metrics[
            "throughput_records_per_second"
        ],
        "transfer_seconds_estimated": execution.metrics[
            "transfer_seconds_estimated"
        ],
        "effective_seconds": execution.metrics["effective_seconds"],
        "effective_throughput_records_per_second": effective_throughput,
        "throughput_target_records_per_second": config.min_throughput_rps,
        "throughput_target_met": throughput_met,
    }

    input_raw = serialize_records(record_tuple)
    decision_signature = sha256_hex(
        canonical_json(
            {
                "query": query.to_dict(),
                "config": config.to_dict(),
                "partitions": [
                    {
                        "partition_id": key.partition_id,
                        "data_signature": stats_by_key[key]["data_signature"],
                        "algorithm": decisions[key].algorithm,
                        "block_size": decisions[key].block_size,
                    }
                    for key in sorted(
                        decisions,
                        key=lambda item: (item.pool_id, item.window_start),
                    )
                ],
            }
        ).encode("utf-8")
    )
    report = {
        "schema_version": 1,
        "run_id": run_label
        or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ"),
        "run_kind": run_kind,
        "seed": seed,
        "scenario": scenario,
        "query": query.to_dict(),
        "config": config.to_dict(),
        "input": {
            "record_count": input_count,
            "assigned_record_count": assigned_count,
            "unassigned_record_count": len(unassigned),
            "sum_partition_record_counts": assigned_count,
            "assignment_consistent": assignment_consistent,
            "input_signature": sha256_hex(input_raw),
            "unassigned_record_ids": [record.record_id for record in unassigned],
        },
        "decision_signature": decision_signature,
        "partitioning": {
            "partition_count": len(partitions),
            "assignments": [
                {
                    "partition_id": key.partition_id,
                    "pool_id": key.pool_id,
                    "window_start": key.window_start,
                    "window_end": key.window_start + query.window_seconds,
                    "record_count": len(partitions[key]),
                    "record_ids": [record.record_id for record in partitions[key]],
                }
                for key in sorted(
                    partitions, key=lambda item: (item.pool_id, item.window_start)
                )
            ],
        },
        "partitions": partition_reports,
        "aggregates": execution.aggregates,
        "reference": {
            "metrics": reference.metrics,
            "partition_metrics": reference.partitions,
            "aggregates": reference.aggregates,
        },
        "consistency": consistency,
        "throughput": throughput,
        "budget": budget,
        "passed": passed,
        "formulas": {
            "compression_ratio": "raw_bytes / compressed_bytes",
            "transfer_seconds": (
                "compressed_bytes * 8 / (bandwidth_mbps * 1000000)"
            ),
            "effective_throughput_rps": (
                "record_count / (wall_seconds + transfer_seconds)"
            ),
            "cpu_utilization_percent": (
                "process_cpu_seconds / wall_seconds * 100"
            ),
            "cpu_budget_pass": "pipeline_cpu_ms <= cpu_budget_ms",
        },
    }
    return KernelRun(
        report=report,
        records=record_tuple,
        partitions=partitions,
        stats_by_key=stats_by_key,
        decisions=decisions,
        execution=execution,
        reference=reference,
        consistency=consistency,
    )


def generate_and_run(
    *, seed: int = 20_261_202, scenario: str = "mixed", config: KernelConfig | None = None
) -> dict[str, Any]:
    dataset = generate_dataset(seed=seed, scenario=scenario)
    return run_kernel(dataset, config or KernelConfig())
