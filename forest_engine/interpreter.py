"""Independent node-by-node evaluator used as the execution baseline."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from .errors import ExecutionError
from .model import AggregateSpec, ExprNode, Operator, Plan
from .result import ExecutionResult, canonical_key, make_group_label


class InterpretCounter:
    def __init__(self, trace: bool = True):
        self.counts: Dict[str, int] = {}
        self.trace_enabled = trace
        self.traces: List[Dict[str, Any]] = []
        self.current_row = None

    def begin_row(self, row_index):
        self.current_row = row_index

    def hit(self, node_id):
        self.counts[node_id] = self.counts.get(node_id, 0) + 1

    def trace(self, node_id, value):
        if self.trace_enabled:
            self.traces.append(
                {"row": self.current_row, "node_id": node_id, "value": value}
            )


def _fail(code, message, node_id):
    raise ExecutionError(f"{code}: {message} (node {node_id})")


def interpret_expr(node: ExprNode, row: Dict[str, Any], counter: InterpretCounter):
    counter.hit(node.node_id)
    if node.kind == "column":
        value = row.get(node.name)
        if value is None and node.null_semantics == "strict":
            _fail("E_NULL_STRICT", "null in strict column expression", node.node_id)
        counter.trace(node.node_id, value)
        return value
    if node.kind in ("int_const", "float_const", "string_const", "bool_const", "const"):
        counter.trace(node.node_id, node.value)
        return node.value
    if node.kind == "compare":
        left = interpret_expr(node.args[0], row, counter)
        right = interpret_expr(node.args[1], row, counter)
        if left is None or right is None:
            if node.null_semantics in ("strict", "never_null"):
                _fail("E_NULL_STRICT", "null in strict comparison", node.node_id)
            value = None
        else:
            left_bool = isinstance(left, bool)
            right_bool = isinstance(right, bool)
            left_num = isinstance(left, (int, float)) and not left_bool
            right_num = isinstance(right, (int, float)) and not right_bool
            if left_bool or right_bool:
                if not (left_bool and right_bool and node.op in ("eq", "ne")):
                    _fail("E_TYPE", "boolean comparison supports only eq/ne", node.node_id)
            elif not (left_num and right_num) and not (
                isinstance(left, str) and isinstance(right, str)
            ):
                _fail("E_TYPE", "comparison operand types are incompatible", node.node_id)
            if node.op == "eq":
                value = left == right
            elif node.op == "ne":
                value = left != right
            elif node.op == "lt":
                value = left < right
            elif node.op == "le":
                value = left <= right
            elif node.op == "gt":
                value = left > right
            elif node.op == "ge":
                value = left >= right
            else:
                _fail("E_TYPE", "unknown comparison operator", node.node_id)
        counter.trace(node.node_id, value)
        return value
    if node.kind == "arith":
        left = interpret_expr(node.args[0], row, counter)
        right = interpret_expr(node.args[1], row, counter)
        if left is None or right is None:
            if node.null_semantics in ("strict", "never_null"):
                _fail("E_NULL_STRICT", "null in strict arithmetic", node.node_id)
            value = None
        else:
            if (
                isinstance(left, bool)
                or isinstance(right, bool)
                or not isinstance(left, (int, float))
                or not isinstance(right, (int, float))
            ):
                _fail("E_TYPE", "arithmetic operands must be numeric", node.node_id)
            try:
                if node.op == "+":
                    value = left + right
                elif node.op == "-":
                    value = left - right
                elif node.op == "*":
                    value = left * right
                elif node.op == "/":
                    if right == 0:
                        _fail("E_DIV_ZERO", "division by zero", node.node_id)
                    value = left / right
                elif node.op == "%":
                    if right == 0:
                        _fail("E_DIV_ZERO", "modulo by zero", node.node_id)
                    value = left % right
                else:
                    _fail("E_TYPE", "unknown arithmetic operator", node.node_id)
            except ExecutionError:
                raise
            except Exception as exc:
                _fail("E_ARITH", str(exc), node.node_id)
            value = float(value) if node.data_type == "float" else int(value)
        counter.trace(node.node_id, value)
        return value
    if node.kind == "logic":
        values = [interpret_expr(arg, row, counter) for arg in node.args]
        for value in values:
            if value is None:
                if node.null_semantics in ("strict", "never_null"):
                    _fail("E_NULL_STRICT", "null in strict logical expression", node.node_id)
            elif not isinstance(value, bool):
                _fail("E_TYPE", "logical operands must be bool", node.node_id)

        if node.null_semantics == "propagate":
            if any(value is None for value in values):
                result = None
            elif node.op == "and":
                result = all(values)
            elif node.op == "or":
                result = any(values)
            elif node.op == "not" and len(values) == 1:
                result = not values[0]
            else:
                _fail("E_TYPE", "invalid logical operator/arity", node.node_id)
        elif node.null_semantics == "three_valued" and node.op == "and":
            result = False if any(value is False for value in values) else (
                None if any(value is None for value in values) else True
            )
        elif node.null_semantics == "three_valued" and node.op == "or":
            result = True if any(value is True for value in values) else (
                None if any(value is None for value in values) else False
            )
        elif node.null_semantics == "three_valued" and node.op == "not":
            if len(values) != 1:
                _fail("E_TYPE", "not requires one operand", node.node_id)
            result = None if values[0] is None else not values[0]
        elif node.op == "and":
            result = all(values)
        elif node.op == "or":
            result = any(values)
        elif node.op == "not":
            if len(values) != 1:
                _fail("E_TYPE", "not requires one operand", node.node_id)
            result = not values[0]
        else:
            _fail("E_TYPE", "unknown logical operator", node.node_id)
        counter.trace(node.node_id, result)
        return result
    if node.kind == "null_check":
        value = interpret_expr(node.args[0], row, counter)
        if node.op == "is_null":
            result = value is None
        elif node.op == "is_not_null":
            result = value is not None
        else:
            _fail("E_TYPE", "unknown null-check operator", node.node_id)
        counter.trace(node.node_id, result)
        return result
    raise ExecutionError(f"cannot interpret unknown expression node {node.kind}")


def _agg_state() -> Dict[str, Any]:
    return {
        "rows": 0,
        "non_null": 0,
        "null_count": 0,
        "sum": 0,
        "tainted": False,
    }


def _agg_update(state: Dict[str, Any], value: Any, spec: AggregateSpec) -> None:
    state["rows"] += 1
    if value is None:
        state["null_count"] += 1
        if spec.null_policy == "propagate":
            state["tainted"] = True
        return
    state["non_null"] += 1
    if spec.op in ("sum", "avg"):
        state["sum"] += value
    elif spec.op in ("min", "max"):
        current = state.get("extreme")
        if current is None:
            state["extreme"] = value
        elif spec.op == "min":
            state["extreme"] = min(current, value)
        else:
            state["extreme"] = max(current, value)


def _agg_value(state: Dict[str, Any], spec: AggregateSpec) -> Any:
    if spec.op == "count":
        return int(state["rows"] if spec.null_policy == "count_rows" else state["non_null"])
    if state.get("tainted"):
        return None
    if spec.op == "sum":
        if state["non_null"] == 0:
            if spec.null_policy != "empty_zero":
                return None
            return 0.0 if spec.data_type == "float" else 0
        return float(state["sum"]) if spec.data_type == "float" else int(state["sum"])
    if spec.op == "avg":
        if state["non_null"] == 0:
            return None
        return float(state["sum"]) / float(state["non_null"])
    if spec.op in ("min", "max"):
        value = state.get("extreme")
        if value is None:
            return None
        return float(value) if spec.data_type == "float" else int(value)
    raise ExecutionError(f"unknown aggregate op {spec.op}")


def _merge_agg(target: Dict[str, Any], source: Dict[str, Any], spec: AggregateSpec) -> None:
    target["rows"] += source["rows"]
    target["non_null"] += source["non_null"]
    target["null_count"] += source["null_count"]
    target["sum"] += source["sum"]
    target["tainted"] = target["tainted"] or source["tainted"]
    if source.get("extreme") is not None:
        current = target.get("extreme")
        if current is None:
            target["extreme"] = source["extreme"]
        elif spec.op == "min":
            target["extreme"] = min(current, source["extreme"])
        else:
            target["extreme"] = max(current, source["extreme"])


def _new_group_state(aggregates: List[AggregateSpec]) -> Dict[str, Any]:
    return {"aggregates": {aggregate.agg_id: _agg_state() for aggregate in aggregates}}


def _increment_view(state: Dict[str, Any], aggregate: AggregateSpec) -> Dict[str, Any]:
    return {
        "name": aggregate.name,
        "op": aggregate.op,
        "rows_seen": int(state["rows"]),
        "non_null": int(state["non_null"]),
        "null_count": int(state["null_count"]),
        "sum": state["sum"],
        "value": _agg_value(state, aggregate),
    }


def _group_values(
    group_state: Dict[str, Any],
    aggregates: List[AggregateSpec],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    values: Dict[str, Any] = {}
    node_values: Dict[str, Any] = {}
    for aggregate in aggregates:
        value = _agg_value(group_state["aggregates"][aggregate.agg_id], aggregate)
        values[aggregate.name] = value
        node_values[aggregate.agg_id] = value
    return values, node_values


def _execute_batch_interpreted(
    plan: Plan,
    aggregate_operator: Operator,
    rows: List[Tuple[int, Dict[str, Any]]],
    counter: InterpretCounter,
    global_groups: Dict[Tuple[Any, ...], Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[int, List[Any]]]:
    local_groups: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    group_for_row: Dict[int, List[Any]] = {}
    aggregates = aggregate_operator.aggregates
    for row_index, row in rows:
        counter.begin_row(row_index)
        group_key = tuple(row.get(name) for name in aggregate_operator.group_by)
        if group_key not in local_groups:
            local_groups[group_key] = _new_group_state(aggregates)
        group_for_row[row_index] = list(group_key)
        local = local_groups[group_key]
        for aggregate in aggregates:
            counter.hit(aggregate.agg_id)
            value = interpret_expr(aggregate.input_expr, row, counter)
            _agg_update(local["aggregates"][aggregate.agg_id], value, aggregate)
            counter.trace(
                aggregate.agg_id,
                _agg_value(local["aggregates"][aggregate.agg_id], aggregate),
            )

    group_rows: List[Dict[str, Any]] = []
    for group_key, local in local_groups.items():
        increments = {
            aggregate.agg_id: _increment_view(
                local["aggregates"][aggregate.agg_id], aggregate
            )
            for aggregate in aggregates
        }
        if group_key not in global_groups:
            global_groups[group_key] = _new_group_state(aggregates)
        global_state = global_groups[group_key]
        cumulative: Dict[str, Any] = {}
        for aggregate in aggregates:
            _merge_agg(
                global_state["aggregates"][aggregate.agg_id],
                local["aggregates"][aggregate.agg_id],
                aggregate,
            )
            cumulative[aggregate.agg_id] = _agg_value(
                global_state["aggregates"][aggregate.agg_id], aggregate
            )
        group_rows.append(
            {
                "group_key": list(group_key),
                "group_label": make_group_label(aggregate_operator.group_by, list(group_key)),
                "increments": increments,
                "cumulative": cumulative,
            }
        )
    return group_rows, group_for_row


def execute_interpreted(
    plan: Plan, dataset, *, batch_size: int = None, trace: bool = True
) -> ExecutionResult:
    if batch_size is None:
        batch_size = plan.batch_size
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size <= 0:
        raise ExecutionError("batch_size must be a positive integer")

    aggregate_operator = None
    for operator in plan.operators:
        if operator.kind == "aggregate":
            aggregate_operator = operator
            break

    counter = InterpretCounter(trace=trace)
    batches: List[Dict[str, Any]] = []
    batch_traces: List[List[Dict[str, Any]]] = []
    batch_counts: List[Dict[str, int]] = []
    row_groups: List[Dict[int, List[Any]]] = []
    global_groups: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    materialized: List[Dict[str, Any]] = []

    total_rows = dataset.row_count
    for batch_index, start in enumerate(range(0, total_rows, batch_size), start=1):
        end = min(start + batch_size, total_rows)
        rows = [(index, dataset.row(index)) for index in range(start, end)]
        trace_start = len(counter.traces)
        count_start = dict(counter.counts)
        group_for_row: Dict[int, List[Any]] = {}
        group_rows: List[Dict[str, Any]] = []

        for operator in plan.operators:
            if operator.kind == "filter":
                kept: List[Tuple[int, Dict[str, Any]]] = []
                for row_index, row in rows:
                    counter.begin_row(row_index)
                    value = interpret_expr(operator.predicate, row, counter)
                    if value is True:
                        kept.append((row_index, row))
                rows = kept
            elif operator.kind == "project":
                projected: List[Tuple[int, Dict[str, Any]]] = []
                for row_index, row in rows:
                    counter.begin_row(row_index)
                    projected.append(
                        (
                            row_index,
                            {
                                item.name: interpret_expr(item.expr, row, counter)
                                for item in operator.outputs
                            },
                        )
                    )
                rows = projected
            elif operator.kind == "aggregate":
                group_rows, group_for_row = _execute_batch_interpreted(
                    plan, operator, rows, counter, global_groups
                )
                break
            else:
                raise ExecutionError(f"unknown operator kind {operator.kind}")
        else:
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
        result_groups: List[Dict[str, Any]] = []
        for group_key, state in global_groups.items():
            values, node_values = _group_values(state, aggregate_operator.aggregates)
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
        "path": "interpreted",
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
        "aggregate_ids": (
            [aggregate.agg_id for aggregate in aggregate_operator.aggregates]
            if aggregate_operator is not None
            else []
        ),
        "node_evaluations": {
            node_id: int(counter.counts.get(node_id, 0))
            for node_id in _planned_node_ids(plan)
        },
    }
    return ExecutionResult(
        path="interpreted",
        payload=payload,
        batch_traces=batch_traces,
        batch_counts=batch_counts,
        row_groups=row_groups,
    )


def _planned_node_ids(plan: Plan) -> List[str]:
    from .fusion import collect_node_ids

    return collect_node_ids(plan)
