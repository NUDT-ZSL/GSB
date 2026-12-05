"""End-to-end orchestration shared by the CLI and the acceptance tests."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np

from . import bitset
from .batching import BatchRun, materialized_selection, run_batches
from .dedup import (
    aggregate,
    backfill_inclusion_list,
    dedup_backfill_global_ids,
    independent_rowwise_aggregation,
)
from .engine import (
    Table,
    final_selected_rows,
    plan_cascade,
    row_by_row_selected,
    run_cascade,
)
from .expression import Node, parse_expression
from .generator import GeneratedDataset, generate_dataset
from .schema import (
    U_CONC,
    U_OBS_TIME,
    U_SOURCE,
    normalize_block,
    version_difference_report,
)
from .storage import BookkeepingStore


@dataclass
class PipelineResult:
    dataset: GeneratedDataset
    table: Table
    root: Node
    version_report: list[dict[str, Any]]
    full_levels: list[Any]
    planned: list[Any]
    batch_runs: list[BatchRun]
    final_rows: tuple[int, ...]
    rowwise_rows: tuple[int, ...]
    dedup_kept: set[int]
    duplicates: list[Any]
    aggregations: list[Any]
    rowwise_aggregations: list[Any]
    backfill_inclusion: list[dict[str, Any]]
    db_path: str
    run_id: int


def build_table(dataset: GeneratedDataset) -> tuple[Table, list[dict[str, Any]]]:
    normalized = [normalize_block(block) for block in dataset.blocks]
    report = version_difference_report(dataset.blocks)
    return Table.from_blocks(normalized), report


def _level_to_dict(level: Any) -> dict[str, Any]:
    return {
        "level_order": level.order,
        "expression": level.node.to_dict(),
        "estimated_selectivity": round(level.estimated_selectivity, 6),
        "evaluated_rows": level.evaluated_rows,
        "selected_rows": level.selected_rows,
        "null_eliminated": level.null_eliminated,
        "cumulative_selectivity": round(level.cumulative_selectivity, 6),
        "selected_bitmap_hex": level.selected_bitmap.hex(),
        "null_bitmap_hex": level.null_bitmap.hex(),
        "vector_bytes": level.vector_bytes,
        "per_predicate_nulls": level.per_predicate_nulls,
    }


def _batch_to_dict(record: Any) -> dict[str, Any]:
    return {
        "batch_index": record.batch_index,
        "global_start": record.global_start,
        "global_end": record.global_end,
        "input_rows": record.input_rows,
        "state": record.state,
        "selected_global_rows": list(record.selected_global_rows),
        "selection_vector_bytes": record.selection_vector_bytes,
        "null_vector_bytes": record.null_vector_bytes,
        "levels": [_level_to_dict(level) for level in record.levels],
    }


def _stats_to_dict(group: Any) -> dict[str, Any]:
    data = asdict(group)
    if np.isnan(group.mean_concentration):
        data["mean_concentration"] = None
    return data


def execute_pipeline(
    expression_text: str,
    batch_sizes: list[int],
    db_path: str | Path,
    seed: int = 20260101,
    null_dense: bool = False,
    **generation_kwargs: Any,
) -> PipelineResult:
    dataset = generate_dataset(seed=seed, null_dense=null_dense, **generation_kwargs)
    table, version_report = build_table(dataset)
    root = parse_expression(expression_text)
    planned = plan_cascade(root, table)

    full_levels = run_cascade(table, planned)
    final_rows = tuple(int(row) for row in final_selected_rows(table, root))
    rowwise_rows = tuple(int(row) for row in row_by_row_selected(table, root))

    batch_runs = run_batches(table, planned, batch_sizes)
    dedup_kept, duplicates = dedup_backfill_global_ids(dataset)
    selected_array = np.asarray(final_rows, dtype=np.int64)
    aggregations = aggregate(dataset, selected_array, dedup_kept)
    rowwise_aggregations = independent_rowwise_aggregation(
        dataset, selected_array, dedup_kept
    )
    inclusion = backfill_inclusion_list(dataset, selected_array, dedup_kept)

    with BookkeepingStore(db_path) as store:
        run_id = store.create_run(dataset, expression_text)
        store.write_batch_runs(run_id, batch_runs)
        store.write_aggregations(run_id, aggregations)

    return PipelineResult(
        dataset=dataset,
        table=table,
        root=root,
        version_report=version_report,
        full_levels=full_levels,
        planned=planned,
        batch_runs=batch_runs,
        final_rows=final_rows,
        rowwise_rows=rowwise_rows,
        dedup_kept=dedup_kept,
        duplicates=duplicates,
        aggregations=aggregations,
        rowwise_aggregations=rowwise_aggregations,
        backfill_inclusion=inclusion,
        db_path=str(db_path),
        run_id=run_id,
    )


def build_report(result: PipelineResult) -> dict[str, Any]:
    dataset = result.dataset
    first_level = result.full_levels[0]
    initial_vector_bytes = bitset.vector_bytes(dataset.n_rows)
    batch_summary = []
    for run in result.batch_runs:
        states: dict[str, int] = {}
        for record in run.records:
            states[record.state] = states.get(record.state, 0) + 1
        batch_summary.append(
            {
                "batch_size": run.batch_size,
                "n_batches": len(run.records),
                "state_counts": states,
                "total_vector_bytes": run.total_vector_bytes,
                "materialized_selected_rows": list(materialized_selection(run)),
                "batches": [_batch_to_dict(record) for record in run.records],
            }
        )

    return {
        "run_id": result.run_id,
        "sqlite_path": result.db_path,
        "seed": dataset.seed,
        "dataset_params": dataset.params,
        "n_rows": dataset.n_rows,
        "filter": result.root.to_dict(),
        "schema_versions": result.version_report,
        "initial_predicate": {
            "expression": first_level.node.to_dict(),
            "initial_selectivity": round(first_level.cumulative_selectivity, 6),
            "selected_rows": first_level.selected_rows,
            "null_eliminated": first_level.null_eliminated,
            "selection_vector_bytes": initial_vector_bytes,
            "null_vector_bytes": initial_vector_bytes,
        },
        "cascade_levels": [_level_to_dict(level) for level in result.full_levels],
        "batch_runs": batch_summary,
        "final_selected_rows": list(result.final_rows),
        "rowwise_selected_rows": list(result.rowwise_rows),
        "cascade_matches_rowwise": list(result.final_rows) == list(result.rowwise_rows),
        "duplicate_backfill_batches": [asdict(item) for item in result.duplicates],
        "backfill_inclusion": result.backfill_inclusion,
        "aggregations": [_stats_to_dict(group) for group in result.aggregations],
        "rowwise_aggregations": [
            _stats_to_dict(group) for group in result.rowwise_aggregations
        ],
        "backfill_affected_sites": sorted(
            {group.site_id for group in result.aggregations
             if group.affected_by_backfill}
        ),
        "null_sensitive_columns": sorted(
            {leaf.col for level in result.planned for leaf in level.leaf_predicates
             if leaf.col in (U_CONC, U_OBS_TIME, U_SOURCE)}
        ),
    }
