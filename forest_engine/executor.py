"""Batch execution for compiled and interpreted paths."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from .compiler import CompiledProgram
from .errors import ExecutionError
from .fusion import collect_node_ids
from .interpreter import execute_interpreted as _execute_interpreted
from .model import Operator, Plan
from .result import ExecutionResult, make_group_label


def _compiled_increment_view(
    program: CompiledProgram,
    state: Dict[str, Any],
    spec: Dict[str, Any],
) -> Dict[str, Any]:
    partial = program.get("_agg_partial")(
        state, spec["op"], spec["null_policy"], spec["data_type"]
    )
    return {
        "name": spec["name"],
        "op": spec["op"],
        "rows_seen": int(state["rows"]),
        "non_null": int(state["non_null"]),
        "null_count": int(state["null_count"]),
        "sum": state["sum"],
        "value": partial,
    }


def _execute_batch_compiled(
    program: CompiledProgram,
    aggregate_operator: Operator,
    rows: List[Tuple[int, Dict[str, Any]]],
    counter,
    global_groups: Dict[Tuple[Any, ...], Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[int, List[Any]]]:
    local_groups: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    group_for_row: Dict[int, List[Any]] = {}
    specs = program.get("AGGREGATE_SPECS")
    accumulators = program.get("AGG_ACCUMULATORS")
    agg_state_factory = program.get("_agg_state")
    merge_agg = program.get("_agg_merge")
    partial_value = program.get("_agg_partial")

    for row_index, row in rows:
        counter.begin_row(row_index)
        group_key = tuple(row.get(name) for name in aggregate_operator.group_by)
        if group_key not in local_groups:
            local_groups[group_key] = {
                "aggregates": {
                    aggregate.agg_id: agg_state_factory()
                    for aggregate in aggregate_operator.aggregates
                }
            }
        group_for_row[row_index] = list(group_key)
        local = local_groups[group_key]
        for aggregate in aggregate_operator.aggregates:
            accumulators[aggregate.agg_id](
                local["aggregates"][aggregate.agg_id], row, counter
            )

    group_rows: List[Dict[str, Any]] = []
    for group_key, local in local_groups.items():
        increments = {}
        for aggregate in aggregate_operator.aggregates:
            state = local["aggregates"][aggregate.agg_id]
            increments[aggregate.agg_id] = _compiled_increment_view(
                program, state, specs[aggregate.agg_id]
            )
        if group_key not in global_groups:
            global_groups[group_key] = {
                "aggregates": {
                    aggregate.agg_id: agg_state_factory()
                    for aggregate in aggregate_operator.aggregates
                }
            }
        global_state = global_groups[group_key]
        cumulative: Dict[str, Any] = {}
        for aggregate in aggregate_operator.aggregates:
            spec = specs[aggregate.agg_id]
            merge_agg(
                global_state["aggregates"][aggregate.agg_id],
                local["aggregates"][aggregate.agg_id],
                spec["op"],
            )
            cumulative[aggregate.agg_id] = partial_value(
                global_state["aggregates"][aggregate.agg_id],
                spec["op"],
                spec["null_policy"],
                spec["data_type"],
            )
        group_rows.append(
            {
                "group_key": list(group_key),
                "group_label": make_group_label(
                    aggregate_operator.group_by, list(group_key)
                ),
                "increments": increments,
                "cumulative": cumulative,
            }
        )
    return group_rows, group_for_row


def execute_compiled(
    plan: Plan,
    dataset,
    program: CompiledProgram,
    *,
    batch_size: int = None,
    trace: bool = True,
    path: str = "compiled_memory",
) -> ExecutionResult:
    if batch_size is None:
        batch_size = plan.batch_size
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size <= 0:
        raise ExecutionError("batch_size must be a positive integer")
    if program.plan.plan_id != plan.plan_id:
        raise ExecutionError("compiled program does not belong to the supplied plan")

    stage_functions = program.get("STAGE_FUNCTIONS")
    operator_by_id = {operator.operator_id: operator for operator in plan.operators}
    aggregate_operator = next(
        (operator for operator in plan.operators if operator.kind == "aggregate"), None
    )
    counter = program.counter(trace=trace)
    batches: List[Dict[str, Any]] = []
    batch_traces: List[List[Dict[str, Any]]] = []
    batch_counts: List[Dict[str, int]] = []
    row_groups: List[Dict[int, List[Any]]] = []
    global_groups: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    materialized: List[Dict[str, Any]] = []
    planned_node_ids = collect_node_ids(plan)

    total_rows = dataset.row_count
    for batch_index, start in enumerate(range(0, total_rows, batch_size), start=1):
        end = min(start + batch_size, total_rows)
        rows = [(index, dataset.row(index)) for index in range(start, end)]
        trace_start = len(counter.traces)
        count_start = dict(counter.counts)
        group_for_row: Dict[int, List[Any]] = {}
        group_rows: List[Dict[str, Any]] = []
        reached_aggregate = False

        for stage in program.stages:
            if stage.kind == "fused_filter_project":
                function = stage_functions[stage.stage_id]
                output: List[Tuple[int, Dict[str, Any]]] = []
                for row_index, row in rows:
                    counter.begin_row(row_index)
                    keep, projected = function(row, counter)
                    if keep:
                        output.append((row_index, projected))
                rows = output
            elif stage.kind == "filter":
                function = stage_functions[stage.stage_id]
                output = []
                for row_index, row in rows:
                    counter.begin_row(row_index)
                    if function(row, counter):
                        output.append((row_index, row))
                rows = output
            elif stage.kind == "project":
                function = stage_functions[stage.stage_id]
                output = []
                for row_index, row in rows:
                    counter.begin_row(row_index)
                    output.append((row_index, function(row, counter)))
                rows = output
            elif stage.kind == "aggregate":
                operator = operator_by_id[stage.operator_ids[0]]
                group_rows, group_for_row = _execute_batch_compiled(
                    program, operator, rows, counter, global_groups
                )
                reached_aggregate = True
                break
            else:
                raise ExecutionError(f"unsupported compiled stage kind {stage.kind}")

        if aggregate_operator is None and not reached_aggregate:
            for _, row in rows:
                materialized.append(row)

        batches.append(
            {
                "batch_index": batch_index,
                "batch_rows": end - start,
                "filtered_rows": len(rows),
                "is_tail": end == total_rows,
                "groups": group_rows,
            }
        )
        batch_traces.append(counter.traces[trace_start:])
        counts_now = dict(counter.counts)
        batch_counts.append(
            {
                node_id: counts_now.get(node_id, 0) - count_start.get(node_id, 0)
                for node_id in counts_now
            }
        )
        row_groups.append(group_for_row)

    if aggregate_operator is not None:
        specs = program.get("AGGREGATE_SPECS")
        partial_value = program.get("_agg_partial")
        result_groups: List[Dict[str, Any]] = []
        for group_key, state in global_groups.items():
            values: Dict[str, Any] = {}
            node_values: Dict[str, Any] = {}
            for aggregate in aggregate_operator.aggregates:
                spec = specs[aggregate.agg_id]
                value = partial_value(
                    state["aggregates"][aggregate.agg_id],
                    spec["op"],
                    spec["null_policy"],
                    spec["data_type"],
                )
                values[spec["name"]] = value
                node_values[aggregate.agg_id] = value
            result_groups.append(
                {
                    "group_key": list(group_key),
                    "group_label": make_group_label(
                        aggregate_operator.group_by, list(group_key)
                    ),
                    "values": values,
                    "node_values": node_values,
                }
            )
        result = result_groups
    else:
        result = materialized

    payload = {
        "path": path,
        "plan_id": plan.plan_id,
        "dataset_id": dataset.dataset_id,
        "batch_size": batch_size,
        "batch_count": len(batches),
        "source_rows": total_rows,
        "result_group_count": len(result),
        "group_by": aggregate_operator.group_by if aggregate_operator else [],
        "aggregate_outputs": (
            [
                {
                    "id": aggregate.agg_id,
                    "name": aggregate.name,
                    "op": aggregate.op,
                    "data_type": aggregate.data_type,
                    "null_policy": aggregate.null_policy,
                }
                for aggregate in aggregate_operator.aggregates
            ]
            if aggregate_operator
            else []
        ),
        "result": result,
        "batches": batches,
        "ledger": batches,
        "aggregate_ids": [
            aggregate.agg_id
            for aggregate in (aggregate_operator.aggregates if aggregate_operator else [])
        ],
        "node_evaluations": {
            node_id: int(counter.counts.get(node_id, 0))
            for node_id in planned_node_ids
        },
    }
    return ExecutionResult(
        path=path,
        payload=payload,
        batch_traces=batch_traces,
        batch_counts=batch_counts,
        row_groups=row_groups,
    )


def execute_interpreted(plan: Plan, dataset, *, batch_size: int = None, trace: bool = True):
    return _execute_interpreted(plan, dataset, batch_size=batch_size, trace=trace)
