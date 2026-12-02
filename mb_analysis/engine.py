from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .data import Column, Dataset
from .errors import RuntimeEvalError
from .expr import (
    CompiledExpression,
    ExprNode,
    ExpressionSpec,
    compile_expression,
    normalize_dtype,
    serialize_node,
    walk_preorder,
)


@dataclass
class EvalValue:
    values: np.ndarray
    mask: np.ndarray
    dtype: str


@dataclass
class NodeStat:
    eval_count: int = 0
    elapsed_ns: int = 0


@dataclass
class EvalTrace:
    stats: dict[int, NodeStat] = field(default_factory=dict)
    values: dict[int, EvalValue] = field(default_factory=dict)

    def add(self, node: ExprNode, elapsed_ns: int) -> None:
        stat = self.stats.setdefault(node.node_id, NodeStat())
        stat.eval_count += 1
        stat.elapsed_ns += max(0, int(elapsed_ns))


def node_label(node: ExprNode) -> str:
    if node.kind == "variable":
        return f"var:{node.variable}"
    if node.kind == "literal":
        return f"const:{node.value!r}"
    if node.kind == "function":
        return f"fn:{node.op}"
    if node.kind == "unary":
        return f"unary:{node.op}"
    return f"binary:{node.op}"


class Evaluator:
    def __init__(
        self,
        *,
        expression_id: str,
        batch_id: str,
        plan_kind: str,
        row_count: int,
    ) -> None:
        self.expression_id = expression_id
        self.batch_id = batch_id
        self.plan_kind = plan_kind
        self.row_count = row_count

    def evaluate(self, root: ExprNode, columns: dict[str, Column]) -> tuple[EvalValue, EvalTrace]:
        trace = EvalTrace()
        result = self._eval(root, columns, trace)
        return result, trace

    def _runtime_error(self, node: ExprNode, message: str) -> RuntimeEvalError:
        return RuntimeEvalError(
            message,
            expression_id=self.expression_id,
            node_id=node.node_id,
            position=node.span[0],
            span=node.span,
            batch_id=self.batch_id,
            plan_kind=self.plan_kind,
        )

    def _finish(self, node: ExprNode, values: np.ndarray, mask: np.ndarray, dtype: str) -> EvalValue:
        mask = np.asarray(mask, dtype=bool)
        if dtype == "float64":
            values = np.asarray(values, dtype=np.float64)
            bad = (~mask) & ~np.isfinite(values)
            if np.any(bad):
                index = int(np.flatnonzero(bad)[0])
                raise self._runtime_error(
                    node,
                    f"non-finite result at row {index}",
                )
        elif dtype == "int64":
            values = np.asarray(values, dtype=np.int64)
        elif dtype == "bool":
            values = np.asarray(values, dtype=bool)
        else:
            raise self._runtime_error(node, f"unknown result dtype {dtype!r}")
        if np.any(mask):
            values = values.copy()
            values[mask] = 0
        return EvalValue(values=values, mask=mask, dtype=dtype)

    def _eval(
        self,
        node: ExprNode,
        columns: dict[str, Column],
        trace: EvalTrace,
    ) -> EvalValue:
        if node.kind == "variable":
            start = time.perf_counter_ns()
            if node.variable not in columns:
                raise self._runtime_error(node, f"column {node.variable!r} is unavailable")
            column = columns[node.variable]
            result = self._finish(
                node,
                column.values.copy(),
                column.mask.copy(),
                column.dtype,
            )
            trace.values[node.node_id] = result
            trace.add(node, time.perf_counter_ns() - start)
            return result
        if node.kind == "literal":
            start = time.perf_counter_ns()
            if node.dtype == "float64":
                values = np.full(self.row_count, float(node.value), dtype=np.float64)
            elif node.dtype == "int64":
                values = np.full(self.row_count, int(node.value), dtype=np.int64)
            else:
                values = np.full(self.row_count, bool(node.value), dtype=bool)
            mask = np.zeros(self.row_count, dtype=bool)
            result = self._finish(node, values, mask, node.dtype or "float64")
            trace.values[node.node_id] = result
            trace.add(node, time.perf_counter_ns() - start)
            return result
        children = [self._eval(child, columns, trace) for child in node.children]
        start = time.perf_counter_ns()
        if node.kind == "unary":
            result = self._eval_unary(node, children[0])
        elif node.kind == "binary":
            result = self._eval_binary(node, children[0], children[1])
        elif node.kind == "function":
            result = self._eval_function(node, children)
        else:
            raise self._runtime_error(node, f"unknown node kind {node.kind!r}")
        trace.values[node.node_id] = result
        trace.add(node, time.perf_counter_ns() - start)
        return result

    def _eval_unary(self, node: ExprNode, child: EvalValue) -> EvalValue:
        dtype = node.dtype or child.dtype
        if node.op == "+":
            values = child.values
        elif node.op == "-":
            values = -child.values
        elif node.op == "not":
            values = np.logical_not(child.values)
        else:
            raise self._runtime_error(node, f"unknown unary operator {node.op!r}")
        return self._finish(node, values, child.mask.copy(), dtype)

    def _eval_binary(
        self,
        node: ExprNode,
        left: EvalValue,
        right: EvalValue,
    ) -> EvalValue:
        op = node.op
        if op in {"+", "-", "*", "/"}:
            mask = left.mask | right.mask
            with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
                if op == "+":
                    values = left.values + right.values
                elif op == "-":
                    values = left.values - right.values
                elif op == "*":
                    values = left.values * right.values
                else:
                    bad_denominator = (~right.mask) & (right.values == 0)
                    if np.any(bad_denominator):
                        index = int(np.flatnonzero(bad_denominator)[0])
                        raise self._runtime_error(
                            node,
                            f"division by zero at row {index}",
                        )
                    values = left.values / right.values
            return self._finish(node, values, mask, node.dtype or "float64")
        if op in {"<", "<=", ">", ">=", "==", "!="}:
            null_rows = left.mask | right.mask
            if np.any(null_rows):
                index = int(np.flatnonzero(null_rows)[0])
                raise self._runtime_error(
                    node,
                    f"null value participates in comparison at row {index}",
                )
            with np.errstate(invalid="ignore"):
                if op == "<":
                    values = left.values < right.values
                elif op == "<=":
                    values = left.values <= right.values
                elif op == ">":
                    values = left.values > right.values
                elif op == ">=":
                    values = left.values >= right.values
                elif op == "==":
                    values = left.values == right.values
                else:
                    values = left.values != right.values
            return self._finish(node, values, np.zeros(self.row_count, dtype=bool), "bool")
        if op in {"and", "or"}:
            mask = left.mask | right.mask
            if op == "and":
                values = np.logical_and(left.values, right.values)
            else:
                values = np.logical_or(left.values, right.values)
            return self._finish(node, values, mask, "bool")
        raise self._runtime_error(node, f"unknown binary operator {op!r}")

    def _eval_function(self, node: ExprNode, args: list[EvalValue]) -> EvalValue:
        mask = np.zeros(self.row_count, dtype=bool)
        for arg in args:
            mask |= arg.mask
        name = node.op
        if name == "abs":
            values = np.abs(args[0].values)
            dtype = node.dtype or args[0].dtype
        elif name == "sqrt":
            bad = (~args[0].mask) & (args[0].values < 0)
            if np.any(bad):
                index = int(np.flatnonzero(bad)[0])
                raise self._runtime_error(node, f"sqrt received a negative argument at row {index}")
            values = np.sqrt(args[0].values)
            dtype = "float64"
        elif name == "sin":
            values = np.sin(args[0].values)
            dtype = "float64"
        elif name == "cos":
            values = np.cos(args[0].values)
            dtype = "float64"
        elif name == "deg2rad":
            values = np.deg2rad(args[0].values)
            dtype = "float64"
        elif name == "rad2deg":
            values = np.rad2deg(args[0].values)
            dtype = "float64"
        elif name == "clamp":
            value, low, high = args
            invalid = (~mask) & (low.values > high.values)
            if np.any(invalid):
                index = int(np.flatnonzero(invalid)[0])
                raise self._runtime_error(
                    node,
                    f"clamp lower bound exceeds upper bound at row {index}",
                )
            values = np.clip(value.values, low.values, high.values)
            dtype = node.dtype or "float64"
        elif name in {"min", "max"}:
            values = args[0].values
            for arg in args[1:]:
                if name == "min":
                    values = np.minimum(values, arg.values)
                else:
                    values = np.maximum(values, arg.values)
            dtype = node.dtype or args[0].dtype
        else:
            raise self._runtime_error(node, f"unknown function {name!r}")
        return self._finish(node, values, mask, dtype)


@dataclass
class PlanEvent:
    event_seq: int
    event_type: str
    batch_id: str
    reason: str
    variable_types: dict[str, str]


@dataclass
class PlanState:
    spec: ExpressionSpec
    plans: list[tuple[int, CompiledExpression]] = field(default_factory=list)
    current: CompiledExpression | None = None
    current_plan_seq: int = 0
    fold_count: int = 0
    reuse_count: int = 0
    events: list[PlanEvent] = field(default_factory=list)

    @property
    def reuse_reasons(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for event in self.events:
            if event.event_type == "reuse":
                counts[event.reason] = counts.get(event.reason, 0) + 1
        return counts

    @property
    def fold_reasons(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for event in self.events:
            if event.event_type == "fold":
                counts[event.reason] = counts.get(event.reason, 0) + 1
        return counts


class PlanManager:
    def __init__(self) -> None:
        self.states: dict[str, PlanState] = {}

    def _add_event(
        self,
        state: PlanState,
        event_type: str,
        batch_id: str,
        reason: str,
        variable_types: dict[str, str],
    ) -> None:
        state.events.append(
            PlanEvent(
                event_seq=len(state.events) + 1,
                event_type=event_type,
                batch_id=batch_id,
                reason=reason,
                variable_types=dict(variable_types),
            )
        )

    def plan_for(
        self,
        spec: ExpressionSpec,
        schema: dict[str, str],
        batch_id: str,
    ) -> CompiledExpression:
        normalized_schema = {
            name: normalize_dtype(dtype) for name, dtype in schema.items()
        }
        state = self.states.get(spec.expression_id)
        if state is None:
            state = PlanState(spec=spec)
            self.states[spec.expression_id] = state
        if state.current is None:
            compiled = compile_expression(spec, normalized_schema)
            state.current = compiled
            state.current_plan_seq = 1
            state.fold_count = 1
            state.plans.append((1, compiled))
            referenced_types = {
                name: normalized_schema[name] for name in compiled.referenced_variables
            }
            self._add_event(state, "fold", batch_id, "initial_compile", referenced_types)
            return compiled
        referenced_types: dict[str, str] = {}
        changes: list[str] = []
        for variable, old_type in state.current.referenced_variables.items():
            new_type = normalized_schema.get(variable)
            if new_type is None:
                changes.append(f"variable_missing:{variable}")
                continue
            referenced_types[variable] = new_type
            if new_type != old_type:
                changes.append(
                    f"variable_type_changed:{variable}({old_type}->{new_type})"
                )
        if state.current.spec.text != spec.text:
            changes.append("expression_text_changed")
        if not changes:
            state.reuse_count += 1
            self._add_event(
                state,
                "reuse",
                batch_id,
                "same_expression_and_referenced_types",
                referenced_types,
            )
            return state.current
        compiled = compile_expression(spec, normalized_schema)
        state.current_plan_seq += 1
        state.current = compiled
        state.fold_count += 1
        state.plans.append((state.current_plan_seq, compiled))
        reason = ";".join(changes)
        referenced_types = {
            name: normalized_schema[name] for name in compiled.referenced_variables
        }
        self._add_event(state, "fold", batch_id, reason, referenced_types)
        return compiled


def _compare_values(
    baseline: EvalValue,
    folded: EvalValue,
) -> tuple[bool, int | None, dict[str, Any] | None]:
    mask_equal = np.array_equal(baseline.mask, folded.mask)
    values_equal = baseline.values.shape == folded.values.shape and np.array_equal(
        baseline.values,
        folded.values,
    )
    if mask_equal and values_equal:
        return True, None, None
    index: int | None = None
    if baseline.values.shape == folded.values.shape:
        unequal = (baseline.mask != folded.mask) | (
            (baseline.mask == 0)
            & (folded.mask == 0)
            & (baseline.values != folded.values)
        )
        rows = np.flatnonzero(unequal)
        if rows.size:
            index = int(rows[0])
    detail: dict[str, Any] = {
        "mask_equal": mask_equal,
        "values_equal": values_equal,
    }
    if index is not None:
        detail["row_index"] = index
        detail["baseline_value"] = (
            None if baseline.mask[index] else _python_scalar(baseline.values[index])
        )
        detail["folded_value"] = (
            None if folded.mask[index] else _python_scalar(folded.values[index])
        )
        detail["baseline_null"] = bool(baseline.mask[index])
        detail["folded_null"] = bool(folded.mask[index])
    return False, index, detail


def _node_values_equal(baseline: EvalValue, folded: EvalValue) -> bool:
    return (
        baseline.values.shape == folded.values.shape
        and np.array_equal(baseline.mask, folded.mask)
        and np.array_equal(baseline.values, folded.values)
    )


def _first_divergent_node(
    plan: CompiledExpression,
    baseline_trace: EvalTrace,
    folded_trace: EvalTrace,
) -> tuple[int, int]:
    original_nodes = list(walk_preorder(plan.original_root))
    for node in reversed(original_nodes):
        baseline_value = baseline_trace.values.get(node.node_id)
        folded_value = folded_trace.values.get(node.node_id)
        if baseline_value is None or folded_value is None:
            continue
        if not _node_values_equal(baseline_value, folded_value):
            return node.node_id, node.node_id
    return plan.original_root.node_id, plan.folded_root.node_id


def _python_scalar(value: Any) -> Any:
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    return value


def _array_json(values: np.ndarray) -> list[Any]:
    return [_python_scalar(value) for value in values.tolist()]


def _plan_summary(plan: CompiledExpression) -> dict[str, Any]:
    fold = plan.fold_result
    return {
        "original_node_count": fold.original_node_count,
        "folded_node_count": fold.folded_node_count,
        "benefit_status": fold.benefit_status,
        "benefit_reason": fold.benefit_reason,
        "saved_evals_per_batch": fold.saved_evals_per_batch,
        "fold_records": fold.fold_records,
        "node_records": fold.node_records,
        "unfolded_variables": fold.unfolded_variables,
        "referenced_variables": dict(sorted(plan.referenced_variables.items())),
        "original_tree": serialize_node(plan.original_root),
        "folded_tree": serialize_node(plan.fold_result.folded_root),
    }


def _aggregate_trace(
    ledger: dict[str, dict[int, dict[str, Any]]],
    expression_id: str,
    plan_kind: str,
    trace: EvalTrace,
    nodes: dict[int, ExprNode],
) -> None:
    expression_ledger = ledger.setdefault(expression_id, {})
    for node_id, stat in trace.stats.items():
        key = (node_id, plan_kind)
        rows = expression_ledger.setdefault("rows", {})
        row = rows.get(key)
        if row is None:
            node = nodes[node_id]
            row = {
                "expression_id": expression_id,
                "plan_kind": plan_kind,
                "node_id": node_id,
                "source_node_id": node_id,
                "label": node_label(node),
                "eval_count": 0,
                "elapsed_ns": 0,
            }
            rows[key] = row
        row["eval_count"] += stat.eval_count
        row["elapsed_ns"] += stat.elapsed_ns


def run_analysis(
    dataset: Dataset,
    *,
    command: str = "evaluate",
    db_path: str | None = None,
) -> tuple[dict[str, Any], Any, Any]:
    manager = PlanManager()
    result_rows: list[dict[str, Any]] = []
    comparison_rows: list[dict[str, Any]] = []
    node_ledger: dict[str, dict[int, dict[str, Any]]] = {}
    first_divergence: dict[str, Any] | None = None
    folded_total_evals = 0
    unfolded_total_evals = 0
    folded_total_ns = 0
    unfolded_total_ns = 0

    for batch in dataset.batches:
        schema = batch.schema
        for spec in dataset.expressions:
            plan = manager.plan_for(spec, schema, batch.batch_id)
            folded_eval, folded_trace = Evaluator(
                expression_id=spec.expression_id,
                batch_id=batch.batch_id,
                plan_kind="folded",
                row_count=batch.row_count,
            ).evaluate(plan.folded_root, batch.columns)
            baseline_eval, baseline_trace = Evaluator(
                expression_id=spec.expression_id,
                batch_id=batch.batch_id,
                plan_kind="unfolded",
                row_count=batch.row_count,
            ).evaluate(plan.original_root, batch.columns)
            consistent, divergence_index, divergence_detail = _compare_values(
                baseline_eval,
                folded_eval,
            )
            divergence_node, folded_divergence_node = _first_divergent_node(
                plan,
                baseline_trace,
                folded_trace,
            )
            folded_nodes = {node.node_id: node for node in walk_preorder(plan.folded_root)}
            baseline_nodes = {
                node.node_id: node for node in walk_preorder(plan.original_root)
            }
            _aggregate_trace(
                node_ledger,
                spec.expression_id,
                "folded",
                folded_trace,
                folded_nodes,
            )
            _aggregate_trace(
                node_ledger,
                spec.expression_id,
                "unfolded",
                baseline_trace,
                baseline_nodes,
            )
            folded_evals = sum(stat.eval_count for stat in folded_trace.stats.values())
            unfolded_evals = sum(stat.eval_count for stat in baseline_trace.stats.values())
            folded_ns = sum(stat.elapsed_ns for stat in folded_trace.stats.values())
            unfolded_ns = sum(stat.elapsed_ns for stat in baseline_trace.stats.values())
            folded_total_evals += folded_evals
            unfolded_total_evals += unfolded_evals
            folded_total_ns += folded_ns
            unfolded_total_ns += unfolded_ns
            result_rows.extend(
                [
                    {
                        "expression_id": spec.expression_id,
                        "batch_id": batch.batch_id,
                        "plan_kind": "folded",
                        "dtype": folded_eval.dtype,
                        "values": _array_json(folded_eval.values),
                        "mask": [bool(item) for item in folded_eval.mask.tolist()],
                        "null_count": int(np.count_nonzero(folded_eval.mask)),
                    },
                    {
                        "expression_id": spec.expression_id,
                        "batch_id": batch.batch_id,
                        "plan_kind": "unfolded",
                        "dtype": baseline_eval.dtype,
                        "values": _array_json(baseline_eval.values),
                        "mask": [bool(item) for item in baseline_eval.mask.tolist()],
                        "null_count": int(np.count_nonzero(baseline_eval.mask)),
                    },
                ]
            )
            comparison_row = {
                "expression_id": spec.expression_id,
                "batch_id": batch.batch_id,
                "consistent": consistent,
                "divergence_index": divergence_index,
                "divergence_node": divergence_node,
                "folded_node": folded_divergence_node,
                "folded_eval_count": folded_evals,
                "unfolded_eval_count": unfolded_evals,
                "folded_elapsed_ns": folded_ns,
                "unfolded_elapsed_ns": unfolded_ns,
                "detail": divergence_detail,
            }
            comparison_rows.append(comparison_row)
            if not consistent and first_divergence is None:
                first_divergence = {
                    "expression_id": spec.expression_id,
                    "batch_id": batch.batch_id,
                    "node_id": divergence_node,
                    "folded_node_id": folded_divergence_node,
                    "row_index": divergence_index,
                    "detail": divergence_detail,
                }

    node_accounts = []
    for expression_id, payload in sorted(node_ledger.items()):
        for row in sorted(
            payload["rows"].values(),
            key=lambda item: (item["plan_kind"], item["node_id"]),
        ):
            node_accounts.append(row)
    expression_eval_counts: dict[str, dict[str, int]] = {}
    for row in node_accounts:
        counts = expression_eval_counts.setdefault(
            row["expression_id"],
            {"folded": 0, "unfolded": 0},
        )
        counts[row["plan_kind"]] += row["eval_count"]
    expression_summaries: list[dict[str, Any]] = []
    for spec in dataset.expressions:
        state = manager.states[spec.expression_id]
        assert state.current is not None
        plan_summary = _plan_summary(state.current)
        expression_summaries.append(
            {
                "expression_id": spec.expression_id,
                "category": spec.category,
                "text": spec.text,
                "fold_count": state.fold_count,
                "reuse_count": state.reuse_count,
                "reuse_reasons": state.reuse_reasons,
                "fold_reasons": state.fold_reasons,
                "plan_count": len(state.plans),
                "saved_evals_total": expression_eval_counts[spec.expression_id]["unfolded"]
                - expression_eval_counts[spec.expression_id]["folded"],
                **plan_summary,
            }
        )

    comparison = {
        "consistent": first_divergence is None,
        "checked_pairs": len(comparison_rows),
        "first_divergence": first_divergence,
        "checks": comparison_rows
        if command in {"compare", "compare-cost", "run-compare"}
        else None,
    }
    totals = {
        "batch_count": len(dataset.batches),
        "expression_count": len(dataset.expressions),
        "folded_eval_count": folded_total_evals,
        "unfolded_eval_count": unfolded_total_evals,
        "eval_count_reduction": unfolded_total_evals - folded_total_evals,
        "folded_elapsed_ns": folded_total_ns,
        "unfolded_elapsed_ns": unfolded_total_ns,
        "elapsed_ns_reduction": unfolded_total_ns - folded_total_ns,
        "folded_elapsed_ms": folded_total_ns / 1_000_000.0,
        "unfolded_elapsed_ms": unfolded_total_ns / 1_000_000.0,
    }
    report: dict[str, Any] = {
        "ok": True,
        "command": command,
        "snapshot": {
            "snapshot_id": dataset.snapshot_id,
            "version_id": dataset.snapshot_id,
            "digest": dataset.snapshot_id,
            "expression_digest": dataset.expression_digest,
            "batches_digest": dataset.batches_digest,
            "seed": dataset.seed,
            "schema_version": dataset.schema_version,
            "digest_matches_embedded": dataset.digest_matches_embedded,
        },
        "expressions": expression_summaries,
        "comparison": comparison,
        "totals": totals,
        "results": result_rows,
        "execution_accounts": node_accounts,
    }
    store = None
    if db_path:
        from .store import ResultStore

        store = ResultStore(db_path)
        inserted = store.save_analysis(
            dataset=dataset,
            manager=manager,
            result_rows=result_rows,
            comparison_rows=comparison_rows,
            node_accounts=node_accounts,
        )
        report["database"] = {
            "path": db_path,
            "snapshot_id": dataset.snapshot_id,
            "inserted": inserted,
            "reused_existing_snapshot": not inserted,
        }
        store.close()
    return report, result_rows, comparison_rows
