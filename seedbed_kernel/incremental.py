"""Incremental batch replanning and comparison with a full recomputation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import time
from typing import Any, Iterable

from .aggregation import aggregate_records
from .consistency import check_consistency
from .executor import execute_compressed
from .models import (
    Dataset,
    KernelConfig,
    MonitoringRecord,
    PartitionKey,
    QueryRequest,
)
from .partitioning import partition_records, partition_stats
from .planner import plan_partitions


@dataclass(slots=True)
class _Stage:
    records: tuple[MonitoringRecord, ...]
    partitions: dict[PartitionKey, list[MonitoringRecord]]
    stats_by_key: dict[PartitionKey, dict[str, Any]]
    decisions: dict[PartitionKey, Any]
    decoded_by_partition: dict[PartitionKey, list[MonitoringRecord]]
    execution_metrics: dict[str, Any]
    compressed_aggregates: list[dict[str, Any]]
    full_report: dict[str, Any]


def _stage(
    records: tuple[MonitoringRecord, ...],
    query: QueryRequest,
    config: KernelConfig,
) -> _Stage:
    from .kernel import run_kernel_detailed

    run = run_kernel_detailed(records, query, config, run_kind="incremental-base")
    return _Stage(
        records=records,
        partitions=run.partitions,
        stats_by_key=run.stats_by_key,
        decisions=run.decisions,
        decoded_by_partition=run.execution.decoded_by_partition,
        execution_metrics=run.execution.metrics,
        compressed_aggregates=run.execution.aggregates,
        full_report=run.report,
    )


def run_incremental(
    dataset: Dataset,
    config: KernelConfig | None = None,
    *,
    batch_indices: Iterable[int] | None = None,
) -> dict[str, Any]:
    """Apply batches one at a time, replanning only affected partitions.

    Each batch is compared against a full recomputation on the same combined
    records. Unaffected partitions reuse their prior decisions and decoded rows.
    """

    effective_config = config or KernelConfig()
    if batch_indices is None:
        selected_indices = list(range(len(dataset.append_batches)))
    else:
        selected_indices = list(batch_indices)
        if any(index < 0 or index >= len(dataset.append_batches) for index in selected_indices):
            raise ValueError("batch index is out of range")
        if selected_indices != sorted(set(selected_indices)):
            selected_indices = sorted(set(selected_indices))

    current_records = dataset.records
    current_stage = _stage(current_records, dataset.query, effective_config)
    batch_reports: list[dict[str, Any]] = []

    for batch_index in selected_indices:
        batch = dataset.append_batches[batch_index]
        combined_records = current_records + batch.records
        combined_partitions, _ = partition_records(combined_records, dataset.query)
        combined_stats = {
            key: partition_stats(items)
            for key, items in combined_partitions.items()
        }

        batch_partitions, _ = partition_records(batch.records, dataset.query)
        affected_keys = set(batch_partitions)
        affected_key_list = sorted(
            affected_keys, key=lambda item: (item.pool_id, item.window_start)
        )

        planning_started = time.process_time_ns()
        if affected_keys:
            replanned = plan_partitions(
                {key: combined_partitions[key] for key in affected_keys},
                {key: combined_stats[key] for key in affected_keys},
                effective_config,
            )
        else:
            replanned = {}
        incremental_planning_cpu_ms = (
            time.process_time_ns() - planning_started
        ) / 1_000_000.0

        decisions = dict(current_stage.decisions)
        decisions.update(replanned)
        for key in combined_partitions:
            if key not in decisions:
                extra_decisions = plan_partitions(
                    {key: combined_partitions[key]},
                    {key: combined_stats[key]},
                    effective_config,
                )
                decisions.update(extra_decisions)

        if affected_keys:
            affected_execution = execute_compressed(
                {key: combined_partitions[key] for key in affected_keys},
                {key: decisions[key] for key in affected_keys},
                dataset.query,
                effective_config,
            )
            incremental_work_metrics = affected_execution.metrics
        else:
            affected_execution = None
            incremental_work_metrics = {
                "record_count": 0,
                "raw_bytes": 0,
                "compressed_bytes": 0,
                "compression_ratio": 0.0,
                "wall_seconds": 0.0,
                "cpu_ms": 0.0,
                "transfer_seconds_estimated": 0.0,
                "effective_throughput_records_per_second": 0.0,
            }

        decoded_by_partition = {
            key: list(items)
            for key, items in current_stage.decoded_by_partition.items()
            if key not in affected_keys
        }
        if affected_execution is not None:
            decoded_by_partition.update(affected_execution.decoded_by_partition)
        if any(key not in decoded_by_partition for key in combined_partitions):
            missing_keys = {
                key: combined_partitions[key]
                for key in combined_partitions
                if key not in decoded_by_partition
            }
            missing_decisions = {key: decisions[key] for key in missing_keys}
            missing_execution = execute_compressed(
                missing_keys, missing_decisions, dataset.query, effective_config
            )
            decoded_by_partition.update(missing_execution.decoded_by_partition)

        all_decoded = [
            record
            for key in sorted(
                decoded_by_partition,
                key=lambda item: (item.pool_id, item.window_start),
            )
            for record in decoded_by_partition[key]
        ]
        incremental_aggregates = aggregate_records(all_decoded, dataset.query)
        full_after = _stage(combined_records, dataset.query, effective_config)
        aggregate_comparison = check_consistency(
            incremental_aggregates,
            full_after.compressed_aggregates,
            dataset.query.query_id,
        )

        plan_differences = _compare_plans(
            decisions, full_after.decisions, affected_keys
        )
        batch_reports.append(
            {
                "batch_id": batch.batch_id,
                "batch_index": batch_index,
                "batch_record_count": len(batch.records),
                "record_count_after": len(combined_records),
                "affected_partition_ids": [
                    key.partition_id for key in affected_key_list
                ],
                "unaffected_partition_count": len(combined_partitions)
                - len(affected_keys),
                "incremental_planning_cpu_ms": incremental_planning_cpu_ms,
                "incremental_work": incremental_work_metrics,
                "affected_decisions": [
                    {
                        "partition_id": key.partition_id,
                        "decision": decisions[key].to_dict(),
                    }
                    for key in affected_key_list
                ],
                "affected_partition_metrics": (
                    affected_execution.partitions
                    if affected_execution is not None
                    else []
                ),
                "incremental_aggregates": incremental_aggregates,
                "full_aggregates": full_after.compressed_aggregates,
                "aggregate_comparison": aggregate_comparison,
                "plan_comparison": plan_differences,
                "full_consistency": full_after.full_report["consistency"],
                "passed": aggregate_comparison["passed"],
            }
        )
        current_records = combined_records
        current_stage = _Stage(
            records=combined_records,
            partitions=combined_partitions,
            stats_by_key=combined_stats,
            decisions=decisions,
            decoded_by_partition=decoded_by_partition,
            execution_metrics=incremental_work_metrics,
            compressed_aggregates=incremental_aggregates,
            full_report=full_after.full_report,
        )

    return {
        "schema_version": 1,
        "run_id": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ"),
        "run_kind": "incremental",
        "query": dataset.query.to_dict(),
        "config": effective_config.to_dict(),
        "selected_batch_indices": selected_indices,
        "batches": batch_reports,
        "passed": all(item["passed"] for item in batch_reports),
        "final_record_count": len(current_records),
        "final_partition_count": len(current_stage.partitions),
        "final_decisions": [
            {
                "partition_id": key.partition_id,
                "decision": current_stage.decisions[key].to_dict(),
            }
            for key in sorted(
                current_stage.decisions,
                key=lambda item: (item.pool_id, item.window_start),
            )
        ],
        "final_aggregates": current_stage.compressed_aggregates,
        "comparison_policy": (
            "only partitions touched by a batch are resampled and replanned; "
            "unaffected decisions and decoded rows are reused, then the merged "
            "aggregate is compared row by row with a full recomputation"
        ),
    }


def _compare_plans(
    incremental: dict[PartitionKey, Any],
    full: dict[PartitionKey, Any],
    affected_keys: set[PartitionKey],
) -> dict[str, Any]:
    differences: list[dict[str, Any]] = []
    for key in sorted(set(incremental) | set(full), key=lambda item: (item.pool_id, item.window_start)):
        left = incremental.get(key)
        right = full.get(key)
        if left is None or right is None:
            differences.append(
                {
                    "partition_id": key.partition_id,
                    "affected": key in affected_keys,
                    "incremental": None if left is None else _plan_view(left),
                    "full": None if right is None else _plan_view(right),
                }
            )
            continue
        if (
            left.algorithm != right.algorithm
            or left.block_size != right.block_size
            or left.budget_plan_status != right.budget_plan_status
            or left.ratio_target_met != right.ratio_target_met
        ):
            differences.append(
                {
                    "partition_id": key.partition_id,
                    "affected": key in affected_keys,
                    "incremental": _plan_view(left),
                    "full": _plan_view(right),
                }
            )
    affected_differences = [
        item for item in differences if item["affected"]
    ]
    return {
        "matched": not differences,
        "affected_partitions_matched": not affected_differences,
        "partitions_compared": len(set(incremental) | set(full)),
        "difference_count": len(differences),
        "affected_difference_count": len(affected_differences),
        "differences": differences,
    }


def _plan_view(decision: Any) -> dict[str, Any]:
    return {
        "algorithm": decision.algorithm,
        "block_size": decision.block_size,
        "estimated_cpu_ms": decision.estimate.estimated_cpu_ms,
        "estimated_compression_ratio": decision.estimate.compression_ratio,
        "cpu_budget_share_ms": decision.cpu_budget_share_ms,
        "budget_plan_status": decision.budget_plan_status,
        "ratio_target_met": decision.ratio_target_met,
    }
