"""End-to-end report orchestration for full and incremental runs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import __version__
from .aggregation import (
    UnitAggregate,
    aggregate_unit,
    compare_groups,
    full_aggregate,
    local_aggregates,
    local_aggregation_report,
    merge_groups,
    public_group_rows,
)
from .config import (
    InputError,
    PartitionSpec,
    Settings,
    adjusted_partition_spec,
    load_manifest,
    normalize_config,
)
from .models import (
    Record,
    disposition_rows,
    disposition_summary,
    prepare_records,
)
from .partitioning import (
    PartitionAssignment,
    SourcePartitionState,
    assess_skew,
    assign_initial_partitions,
    build_source_state,
    build_states,
    evaluate_balance,
    split_plan_report,
)


@dataclass
class Analysis:
    records: list[Record]
    assignment: PartitionAssignment
    states: dict[str, SourcePartitionState]
    aggregates: list[UnitAggregate]
    merged_groups: dict[tuple[str, str, str], tuple[int, int]]
    baseline_groups: dict[tuple[str, str, str], tuple[int, int]]
    consistency: dict[str, Any]
    skew: dict[str, Any]
    split_plan: dict[str, Any]
    local: dict[str, Any]
    balance: dict[str, Any]


def _analyze(
    records: Sequence[Record],
    spec: PartitionSpec,
    settings: Settings,
) -> Analysis:
    assignment = assign_initial_partitions(records, spec)
    states = build_states(
        assignment,
        hot_key_threshold=settings.hot_key_threshold,
        max_records_per_subpartition=settings.max_records_per_subpartition,
    )
    aggregates = local_aggregates(states)
    merged = merge_groups(aggregates)
    baseline = full_aggregate(records)
    consistency = compare_groups(merged, baseline)
    skew = assess_skew(
        assignment,
        hot_key_threshold=settings.hot_key_threshold,
        min_partition_records=settings.min_partition_records,
    )
    split_plan = split_plan_report(
        states,
        input_record_count=len(records),
        max_records_per_subpartition=settings.max_records_per_subpartition,
    )
    local = local_aggregation_report(states)
    balance = evaluate_balance(
        states,
        total_record_count=len(records),
        parallel_slots=settings.parallel_slots,
        per_record_ms=settings.per_record_ms,
        max_records_per_subpartition=settings.max_records_per_subpartition,
    )
    return Analysis(
        records=list(records),
        assignment=assignment,
        states=states,
        aggregates=aggregates,
        merged_groups=merged,
        baseline_groups=baseline,
        consistency=consistency,
        skew=skew,
        split_plan=split_plan,
        local=local,
        balance=balance,
    )


def _partition_sets(assignment: PartitionAssignment) -> dict[str, set[int]]:
    return {
        partition_id: {
            record.source_order
            for record in assignment.members.get(partition_id, [])
        }
        for partition_id in assignment.partition_ids
    }


def _recompute_scope(
    old_assignment: PartitionAssignment,
    new_assignment: PartitionAssignment,
) -> tuple[list[str], list[str], int, int]:
    old_sets = _partition_sets(old_assignment)
    new_sets = _partition_sets(new_assignment)
    if (
        old_assignment.spec.record_key_fields
        != new_assignment.spec.record_key_fields
    ):
        affected = list(new_assignment.partition_ids)
    else:
        affected = [
            partition_id
            for partition_id in new_assignment.partition_ids
            if old_sets.get(partition_id) != new_sets[partition_id]
        ]
    reused = [
        partition_id
        for partition_id in new_assignment.partition_ids
        if partition_id not in set(affected)
    ]
    changed_count = sum(
        1
        for record, old_route in old_assignment.routes.items()
        if new_assignment.routes[record].partition_id != old_route.partition_id
    )
    new_count = sum(
        1 for record in new_assignment.routes if record not in old_assignment.routes
    )
    return affected, reused, changed_count, new_count


def _mixed_states(
    *,
    old_states: Mapping[str, SourcePartitionState],
    new_assignment: PartitionAssignment,
    affected: Sequence[str],
    settings: Settings,
) -> dict[str, SourcePartitionState]:
    affected_set = set(affected)
    mixed: dict[str, SourcePartitionState] = {}
    for partition_id in new_assignment.partition_ids:
        if partition_id not in affected_set and partition_id in old_states:
            mixed[partition_id] = old_states[partition_id]
        else:
            mixed[partition_id] = build_source_state(
                partition_id,
                new_assignment.members.get(partition_id, []),
                hot_key_threshold=settings.hot_key_threshold,
                max_records_per_subpartition=(
                    settings.max_records_per_subpartition
                ),
                key_fields=new_assignment.spec.record_key_fields,
            )
    return mixed


def _unit_signature(
    states: Mapping[str, SourcePartitionState],
) -> dict[str, tuple[Any, ...]]:
    signature: dict[str, tuple[Any, ...]] = {}
    for partition_id in sorted(states):
        for aggregate in (aggregate_unit(unit) for unit in states[partition_id].units):
            signature[aggregate.unit.unit_id] = (
                aggregate.unit.source_partition_id,
                aggregate.unit.kind,
                aggregate.unit.owner_key,
                aggregate.unit.salted_key,
                aggregate.record_count,
                aggregate.accepted_record_count,
                aggregate.rejected_record_count,
                tuple(sorted(aggregate.groups.items())),
            )
    return signature


def _mixed_conservation(
    states: Mapping[str, SourcePartitionState], input_record_count: int
) -> dict[str, Any]:
    orders: list[int] = []
    for partition_id in sorted(states):
        for unit in states[partition_id].units:
            orders.extend(record.source_order for record in unit.records)
    return {
        "input_record_count": input_record_count,
        "allocated_record_count": len(orders),
        "unique_allocated_record_count": len(set(orders)),
        "valid": (
            len(orders) == input_record_count
            and len(set(orders)) == input_record_count
        ),
    }


def _scope_rows(
    *,
    old_assignment: PartitionAssignment,
    new_assignment: PartitionAssignment,
    new_states: Mapping[str, SourcePartitionState],
    affected: Sequence[str],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for partition_id in sorted(affected):
        before_count = len(old_assignment.members.get(partition_id, []))
        after_count = len(new_assignment.members.get(partition_id, []))
        heavy = [
            {
                "partition_key": plan.key,
                "record_count": plan.record_count,
                "split_count": plan.split_count,
            }
            for plan in new_states[partition_id].heavy_plans
        ]
        rows.append(
            {
                "partition_id": partition_id,
                "before_record_count": before_count,
                "after_record_count": after_count,
                "re_split": True,
                "heavy_keys_after": heavy,
            }
        )
    return rows


def _incremental_result(
    *,
    scenario: str,
    old_analysis: Analysis,
    new_analysis: Analysis,
    new_assignment: PartitionAssignment,
    new_records: Sequence[Record],
    settings: Settings,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    affected, reused, changed_count, new_count = _recompute_scope(
        old_analysis.assignment, new_assignment
    )
    mixed = _mixed_states(
        old_states=old_analysis.states,
        new_assignment=new_assignment,
        affected=affected,
        settings=settings,
    )
    mixed_aggregates = local_aggregates(mixed)
    mixed_merged = merge_groups(mixed_aggregates)
    comparison = compare_groups(mixed_merged, new_analysis.baseline_groups)
    mixed_signature = _unit_signature(mixed)
    full_signature = _unit_signature(new_analysis.states)
    local_match = mixed_signature == full_signature
    conservation = _mixed_conservation(mixed, len(new_records))
    affected_rows = _scope_rows(
        old_assignment=old_analysis.assignment,
        new_assignment=new_assignment,
        new_states=mixed,
        affected=affected,
    )
    local = local_aggregation_report(mixed, partition_ids=affected)
    old_sets = _partition_sets(old_analysis.assignment)
    new_sets = _partition_sets(new_assignment)
    affected_old = [
        partition_id
        for partition_id in old_analysis.assignment.partition_ids
        if old_sets[partition_id] != new_sets.get(partition_id)
    ]
    result: dict[str, Any] = {
        "scenario": scenario,
        "input_record_count": len(new_records),
        "input_disposition_summary": disposition_summary(new_records),
        "input_record_dispositions": disposition_rows(new_records),
        "affected_partition_count": len(affected),
        "recomputed_partition_count": len(affected),
        "reused_partition_count": len(reused),
        "affected_partitions": sorted(affected),
        "affected_old_partitions": sorted(affected_old),
        "recomputed_partitions": sorted(affected),
        "reused_partitions": sorted(reused),
        "records_with_changed_partition": changed_count,
        "new_records_without_prior_route": new_count,
        "affected_scope": affected_rows,
        "recomputed_local_aggregation": local,
        "merged_group_count": len(mixed_merged),
        "merge_matches_full_recompute": comparison["consistent"],
        "local_partition_results_match_full_recompute": local_match,
        "local_match": local_match,
        "recompute_conservation": conservation,
        "comparison": comparison,
        "only_affected_partitions_recomputed": True,
    }
    if extra:
        result.update(dict(extra))
    return result


def _effective_config(
    settings: Settings,
) -> dict[str, Any]:
    return {
        "seed": settings.seed,
        "partitioning": {
            "function": settings.initial_partitioning.function,
            "partition_count": settings.initial_partitioning.partition_count,
            "record_key_fields": list(
                settings.initial_partitioning.record_key_fields
            ),
            "case_ranges": [
                dict(item) for item in settings.initial_partitioning.case_ranges
            ],
        },
        "thresholds": {
            "min_partition_records": settings.min_partition_records,
            "hot_key_threshold": settings.hot_key_threshold,
            "max_records_per_subpartition": (
                settings.max_records_per_subpartition
            ),
        },
        "parallel_slots": settings.parallel_slots,
        "parallel": {"per_record_ms": settings.per_record_ms},
        "incremental": {
            "base_batch_id": settings.base_batch_id,
            "append_batch_ids": list(settings.append_batch_ids),
            "routing_adjustment": dict(settings.routing_adjustment),
        },
    }


def build_report(
    raw_config: Mapping[str, Any], manifest: Mapping[str, Any]
) -> dict[str, Any]:
    settings = normalize_config(raw_config)
    raw_records = manifest.get("records", [])
    all_records = prepare_records(raw_records)
    base_records = [
        record for record in all_records if record.batch_id == settings.base_batch_id
    ]
    if not base_records:
        raise InputError(
            f"manifest contains no records for base batch {settings.base_batch_id!r}"
        )

    base_analysis = _analyze(
        base_records, settings.initial_partitioning, settings
    )
    base_dispositions = disposition_summary(base_records)
    partition_allocated_count = sum(
        len(base_analysis.assignment.members[partition_id])
        for partition_id in base_analysis.assignment.partition_ids
    )
    all_records_accounted = (
        partition_allocated_count == len(base_records)
        and base_analysis.local["record_count"] == len(base_records)
        and base_dispositions["accepted_plus_rejected_equals_input"]
        and base_analysis.split_plan["conservation"]["valid"]
    )

    append_record_ids = set(settings.append_batch_ids)
    append_records = [
        record for record in all_records if record.batch_id in append_record_ids
    ]
    append_input_records = list(base_records) + append_records
    append_identifier_by_order = {
        record.source_order for record in append_records
    }
    append_analysis = _analyze(
        append_input_records,
        settings.initial_partitioning,
        settings,
    )
    append_incremental = _incremental_result(
        scenario="append",
        old_analysis=base_analysis,
        new_analysis=append_analysis,
        new_assignment=append_analysis.assignment,
        new_records=append_input_records,
        settings=settings,
        extra={
            "append_batch_ids": list(settings.append_batch_ids),
            "appended_record_count": len(append_identifier_by_order),
            "updated_total_record_count": len(append_input_records),
        },
    )

    adjusted_spec, adjustment_dispositions = adjusted_partition_spec(settings)
    routing_analysis_new = _analyze(
        all_records,
        adjusted_spec,
        settings,
    )
    routing_analysis_old = _analyze(
        all_records,
        settings.initial_partitioning,
        settings,
    )
    routing_incremental = _incremental_result(
        scenario="routing_adjustment",
        old_analysis=routing_analysis_old,
        new_analysis=routing_analysis_new,
        new_assignment=routing_analysis_new.assignment,
        new_records=all_records,
        settings=settings,
        extra={
            "partitioning_before": {
                "function": settings.initial_partitioning.function,
                "partition_count": settings.initial_partitioning.partition_count,
            },
            "partitioning_after": {
                "function": adjusted_spec.function,
                "partition_count": adjusted_spec.partition_count,
            },
            "adjustment_config_dispositions": adjustment_dispositions,
        },
    )

    incremental_matches_full = (
        append_incremental["merge_matches_full_recompute"]
        and append_incremental["local_partition_results_match_full_recompute"]
        and routing_incremental["merge_matches_full_recompute"]
        and routing_incremental["local_partition_results_match_full_recompute"]
    )
    acceptance = {
        "skew_detected": base_analysis.skew["skew_detected"],
        "split_conservation_ok": base_analysis.split_plan["conservation"][
            "valid"
        ],
        "merged_matches_single_stage": base_analysis.consistency["consistent"],
        "balance_ratio_strictly_improved": base_analysis.balance[
            "ratio_strictly_improved"
        ],
        "incremental_matches_full": incremental_matches_full,
        "all_records_accounted": all_records_accounted,
        "boundary_records_accounted": (
            base_dispositions["input_record_count"]
            == base_dispositions["accepted_record_count"]
            + base_dispositions["rejected_record_count"]
        ),
    }
    acceptance["passed"] = all(acceptance.values())

    return {
        "schema_version": 1,
        "application": "claim-skew-local-lab",
        "application_version": __version__,
        "metadata": {
            "deterministic": True,
            "generator": manifest.get("generator", "unknown"),
            "manifest_seed": manifest.get("seed"),
            "config_seed": settings.seed,
            "base_batch_id": settings.base_batch_id,
            "base_record_count": len(base_records),
            "manifest_record_count": len(all_records),
            "append_record_count": len(append_records),
            "effective_config": _effective_config(settings),
            "partition_declaration": {
                "function": settings.initial_partitioning.function,
                "partition_count": (
                    settings.initial_partitioning.partition_count
                ),
                "record_key_fields": list(
                    settings.initial_partitioning.record_key_fields
                ),
                "case_ranges": [
                    dict(item)
                    for item in settings.initial_partitioning.case_ranges
                ],
            },
        },
        "config_dispositions": [dict(item) for item in settings.dispositions],
        "input": {
            "batch_ids": [
                item.get("batch_id")
                for item in manifest.get("batches", [])
                if isinstance(item, dict)
            ],
            "disposition_summary": base_dispositions,
            "record_dispositions": disposition_rows(base_records),
            "all_partition_records_accounted": (
                partition_allocated_count == len(base_records)
            ),
        },
        "skew_assessment": base_analysis.skew,
        "split_plan": base_analysis.split_plan,
        "local_aggregation": base_analysis.local,
        "merge_aggregation": {
            "group_count": len(base_analysis.merged_groups),
            "groups": public_group_rows(base_analysis.merged_groups),
        },
        "single_stage_aggregation": {
            "group_count": len(base_analysis.baseline_groups),
            "groups": public_group_rows(base_analysis.baseline_groups),
        },
        "consistency_check": base_analysis.consistency,
        "balance_comparison": base_analysis.balance,
        "incremental_runs": {
            "append": append_incremental,
            "routing_adjustment": routing_incremental,
            "all_incremental_runs_match_full": incremental_matches_full,
        },
        "acceptance": acceptance,
    }


def run_pipeline(
    config_path: str | Path,
    manifest_path: str | Path,
) -> dict[str, Any]:
    from .config import read_json

    raw_config = read_json(config_path)
    manifest = load_manifest(manifest_path)
    return build_report(raw_config, manifest)
