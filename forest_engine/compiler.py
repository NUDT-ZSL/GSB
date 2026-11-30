"""Compile typed expression trees into reusable Python source."""

from __future__ import annotations

import importlib.util
import itertools
import os
import sys
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .errors import ExecutionError
from .fusion import build_fusion_stages, collect_node_ids, walk_nodes
from .model import ExprNode, FusionStage, Plan

_MODULE_COUNTER = itertools.count()

HELPER_SOURCE = r'''
import math


class RuntimeFault(Exception):
    code = "E_EXEC"


class EvalCounter:
    def __init__(self, trace=False):
        self.counts = {}
        self.trace_enabled = bool(trace)
        self.traces = []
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
    raise RuntimeFault("%s: %s (node %s)" % (code, message, node_id))


def _enter(ctx, node_id):
    if ctx is not None:
        ctx.hit(node_id)


def _trace(ctx, node_id, value):
    if ctx is not None:
        ctx.trace(node_id, value)
    return value


def _column(value, node_id, semantics):
    if value is None and semantics == "strict":
        _fail("E_NULL_STRICT", "null in strict column expression", node_id)
    return value


def _compare(left, right, op, node_id, semantics):
    if left is None or right is None:
        if semantics in ("strict", "never_null"):
            _fail("E_NULL_STRICT", "null in strict comparison", node_id)
        return None

    left_bool = isinstance(left, bool)
    right_bool = isinstance(right, bool)
    left_num = isinstance(left, (int, float)) and not left_bool
    right_num = isinstance(right, (int, float)) and not right_bool
    if left_bool or right_bool:
        if not (left_bool and right_bool and op in ("eq", "ne")):
            _fail("E_TYPE", "boolean comparison supports only eq/ne", node_id)
    elif not (left_num and right_num) and not (
        isinstance(left, str) and isinstance(right, str)
    ):
        _fail("E_TYPE", "comparison operand types are incompatible", node_id)

    if op == "eq":
        return left == right
    if op == "ne":
        return left != right
    if op == "lt":
        return left < right
    if op == "le":
        return left <= right
    if op == "gt":
        return left > right
    if op == "ge":
        return left >= right
    _fail("E_TYPE", "unknown comparison operator", node_id)


def _arith(left, right, op, result_type, node_id, semantics):
    if left is None or right is None:
        if semantics in ("strict", "never_null"):
            _fail("E_NULL_STRICT", "null in strict arithmetic", node_id)
        return None
    if (
        isinstance(left, bool)
        or isinstance(right, bool)
        or not isinstance(left, (int, float))
        or not isinstance(right, (int, float))
    ):
        _fail("E_TYPE", "arithmetic operands must be numeric", node_id)
    try:
        if op == "+":
            value = left + right
        elif op == "-":
            value = left - right
        elif op == "*":
            value = left * right
        elif op == "/":
            if right == 0:
                _fail("E_DIV_ZERO", "division by zero", node_id)
            value = left / right
        elif op == "%":
            if right == 0:
                _fail("E_DIV_ZERO", "modulo by zero", node_id)
            value = left % right
        else:
            _fail("E_TYPE", "unknown arithmetic operator", node_id)
    except RuntimeFault:
        raise
    except Exception as exc:
        _fail("E_ARITH", str(exc), node_id)
    if result_type == "float":
        return float(value)
    return int(value)


def _logic(op, values, node_id, semantics):
    for value in values:
        if value is None:
            if semantics in ("strict", "never_null"):
                _fail("E_NULL_STRICT", "null in strict logical expression", node_id)
        elif not isinstance(value, bool):
            _fail("E_TYPE", "logical operands must be bool", node_id)

    if semantics == "propagate":
        if any(value is None for value in values):
            return None
    elif semantics == "three_valued":
        if op == "and":
            if any(value is False for value in values):
                return False
            if any(value is None for value in values):
                return None
            return True
        if op == "or":
            if any(value is True for value in values):
                return True
            if any(value is None for value in values):
                return None
            return False
        if op == "not":
            if len(values) != 1:
                _fail("E_TYPE", "not requires one operand", node_id)
            if values[0] is None:
                return None
            return not values[0]

    if op == "and":
        return all(values)
    if op == "or":
        return any(values)
    if op == "not":
        if len(values) != 1:
            _fail("E_TYPE", "not requires one operand", node_id)
        return not values[0]
    _fail("E_TYPE", "unknown logical operator", node_id)


def _null_check(value, op, node_id):
    if op == "is_null":
        return value is None
    if op == "is_not_null":
        return value is not None
    _fail("E_TYPE", "unknown null-check operator", node_id)


def _filter_keep(value):
    return value is True


def _agg_state():
    return {
        "rows": 0,
        "non_null": 0,
        "null_count": 0,
        "sum": 0,
        "tainted": False,
    }


def _agg_update(state, value, op, policy):
    state["rows"] += 1
    if value is None:
        state["null_count"] += 1
        if policy == "propagate":
            state["tainted"] = True
        return
    state["non_null"] += 1
    if op in ("sum", "avg"):
        state["sum"] += value
    elif op in ("min", "max"):
        current = state.get("extreme")
        if current is None:
            state["extreme"] = value
        elif op == "min":
            state["extreme"] = min(current, value)
        else:
            state["extreme"] = max(current, value)


def _cast_result(value, data_type):
    if value is None:
        return None
    if data_type == "float":
        return float(value)
    if data_type == "int":
        return int(value)
    return value


def _agg_partial(state, op, policy, data_type):
    if op == "count":
        if policy == "count_rows":
            return int(state["rows"])
        return int(state["non_null"])
    if state.get("tainted"):
        return None
    if op == "sum":
        if state["non_null"] == 0:
            return 0.0 if policy == "empty_zero" and data_type == "float" else (
                0 if policy == "empty_zero" else None
            )
        return _cast_result(state["sum"], data_type)
    if op == "avg":
        if state["non_null"] == 0:
            return None
        return float(state["sum"]) / float(state["non_null"])
    if op in ("min", "max"):
        return _cast_result(state.get("extreme"), data_type)
    _fail("E_TYPE", "unknown aggregate op", "<aggregate>")


def _agg_merge(target, source, op):
    target["rows"] += source["rows"]
    target["non_null"] += source["non_null"]
    target["null_count"] += source["null_count"]
    target["sum"] += source["sum"]
    target["tainted"] = target["tainted"] or source["tainted"]
    if source.get("extreme") is not None:
        current = target.get("extreme")
        if current is None:
            target["extreme"] = source["extreme"]
        else:
            target["extreme"] = min(current, source["extreme"]) if op == "min" else max(current, source["extreme"])


def _finalize_groups(group_states, group_keys, group_labels, aggregate_specs):
    result = []
    for group_key, group_label in zip(group_keys, group_labels):
        state = group_states[group_key]
        values = {}
        node_values = {}
        for aggregate_id, spec in aggregate_specs.items():
            aggregate_state = state["aggregates"][aggregate_id]
            value = _agg_partial(
                aggregate_state,
                spec["op"],
                spec["null_policy"],
                spec["data_type"],
            )
            values[spec["name"]] = value
            node_values[aggregate_id] = value
        result.append(
            {
                "group_key": list(group_key),
                "group_label": group_label,
                "values": values,
                "node_values": node_values,
            }
        )
    return result
'''


def _node_function_name(index: int) -> str:
    return f"_expr_{index}"


def _operator_function_name(index: int) -> str:
    return f"_op_{index}"


def _fused_function_name(index: int) -> str:
    return f"_fused_{index}"


def _aggregate_function_name(index: int) -> str:
    return f"_agg_{index}_accumulate"


def _all_nodes(plan: Plan) -> List[ExprNode]:
    seen = set()
    result: List[ExprNode] = []
    for operator in plan.operators:
        roots: List[ExprNode] = []
        if operator.kind == "filter" and operator.predicate is not None:
            roots.append(operator.predicate)
        elif operator.kind == "project":
            roots.extend(item.expr for item in operator.outputs)
        elif operator.kind == "aggregate":
            roots.extend(aggregate.input_expr for aggregate in operator.aggregates)
        for root in roots:
            for node in walk_nodes(root):
                if node.node_id not in seen:
                    seen.add(node.node_id)
                    result.append(node)
    return result


def _emit_expr(node: ExprNode, name_by_id: Dict[str, str]) -> List[str]:
    lines = [f"def {name_by_id[node.node_id]}(row, ctx=None):"]
    lines.append(f'    _enter(ctx, {node.node_id!r})')
    if node.kind == "column":
        lines.append(f"    _value = row.get({node.name!r})")
        lines.append(
            f"    return _trace(ctx, {node.node_id!r}, "
            f"_column(_value, {node.node_id!r}, {node.null_semantics!r}))"
        )
        return lines
    if node.kind in ("int_const", "float_const", "string_const", "bool_const", "const"):
        lines.append(
            f"    return _trace(ctx, {node.node_id!r}, {node.value!r})"
        )
        return lines
    if node.kind == "compare":
        for index, arg in enumerate(node.args):
            lines.append(f"    _arg_{index} = {name_by_id[arg.node_id]}(row, ctx)")
        lines.append(
            f"    return _trace(ctx, {node.node_id!r}, "
            f"_compare(_arg_0, _arg_1, {node.op!r}, {node.node_id!r}, "
            f"{node.null_semantics!r}))"
        )
        return lines
    if node.kind == "arith":
        for index, arg in enumerate(node.args):
            lines.append(f"    _arg_{index} = {name_by_id[arg.node_id]}(row, ctx)")
        lines.append(
            f"    return _trace(ctx, {node.node_id!r}, "
            f"_arith(_arg_0, _arg_1, {node.op!r}, {node.data_type!r}, "
            f"{node.node_id!r}, {node.null_semantics!r}))"
        )
        return lines
    if node.kind == "logic":
        values = []
        for index, arg in enumerate(node.args):
            lines.append(f"    _arg_{index} = {name_by_id[arg.node_id]}(row, ctx)")
            values.append(f"_arg_{index}")
        lines.append(
            f"    return _trace(ctx, {node.node_id!r}, "
            f"_logic({node.op!r}, [{', '.join(values)}], "
            f"{node.node_id!r}, {node.null_semantics!r}))"
        )
        return lines
    if node.kind == "null_check":
        arg = node.args[0]
        lines.append(f"    _arg_0 = {name_by_id[arg.node_id]}(row, ctx)")
        lines.append(
            f"    return _trace(ctx, {node.node_id!r}, "
            f"_null_check(_arg_0, {node.op!r}, {node.node_id!r}))"
        )
        return lines
    raise ExecutionError(f"cannot emit unknown expression node {node.kind}")


def generate_source(plan: Plan, stages: Optional[List[FusionStage]] = None) -> str:
    if stages is None:
        stages = build_fusion_stages(plan)
    nodes = _all_nodes(plan)
    name_by_id = {node.node_id: _node_function_name(index) for index, node in enumerate(nodes)}
    operator_map = {operator.operator_id: operator for operator in plan.operators}
    operator_function_names: Dict[str, str] = {}
    for index, operator in enumerate(plan.operators):
        operator_function_names[operator.operator_id] = _operator_function_name(index)

    lines: List[str] = [
        '"""Generated forest expression plan. Do not edit by hand."""',
        "",
        HELPER_SOURCE.strip(),
        "",
        f"PLAN_ID = {plan.plan_id!r}",
        f"SOURCE_BATCH_SIZE = {plan.batch_size!r}",
        f"EXPR_NODE_IDS = {collect_node_ids(plan)!r}",
        "",
        "# Expression node functions",
    ]
    for node in nodes:
        lines.extend(_emit_expr(node, name_by_id))
        lines.append("")

    lines.append("# Operator functions")
    for operator in plan.operators:
        if operator.kind == "filter":
            function_name = operator_function_names[operator.operator_id]
            predicate_name = name_by_id[operator.predicate.node_id]
            lines.append(f"def {function_name}(row, ctx=None):")
            lines.append(f"    return _filter_keep({predicate_name}(row, ctx))")
            lines.append("")
        elif operator.kind == "project":
            function_name = operator_function_names[operator.operator_id]
            lines.append(f"def {function_name}(row, ctx=None):")
            lines.append("    return {")
            for item in operator.outputs:
                lines.append(
                    f"        {item.name!r}: {name_by_id[item.expr.node_id]}(row, ctx),"
                )
            lines.append("    }")
            lines.append("")

    lines.append("# Fusion stage functions")
    fused_stage_map: Dict[str, str] = {}
    fused_index = 0
    for stage in stages:
        if stage.kind != "fused_filter_project":
            continue
        filter_operator = operator_map[stage.filter_operator]
        project_operator = operator_map[stage.project_operator]
        function_name = _fused_function_name(fused_index)
        fused_index += 1
        predicate_name = name_by_id[filter_operator.predicate.node_id]
        project_name = operator_function_names[project_operator.operator_id]
        lines.append(f"def {function_name}(row, ctx=None):")
        lines.append(f"    _keep = {predicate_name}(row, ctx)")
        lines.append("    if not _filter_keep(_keep):")
        lines.append("        return (False, None)")
        lines.append(f"    return (True, {project_name}(row, ctx))")
        lines.append("")
        fused_stage_map[stage.stage_id] = function_name

    aggregate_function_names: Dict[str, str] = {}
    aggregate_specs: Dict[str, Dict[str, Any]] = {}
    for index, operator in enumerate(plan.operators):
        if operator.kind != "aggregate":
            continue
        for aggregate in operator.aggregates:
            function_name = _aggregate_function_name(index)
            # Aggregate names must remain unique for a clear node ledger.
            function_name = f"_agg_{len(aggregate_function_names)}_accumulate"
            aggregate_function_names[aggregate.agg_id] = function_name
            input_name = name_by_id[aggregate.input_expr.node_id]
            lines.append(f"def {function_name}(state, row, ctx=None):")
            lines.append(f'    _enter(ctx, {aggregate.agg_id!r})')
            lines.append(f"    _value = {input_name}(row, ctx)")
            lines.append(
                f"    _agg_update(state, _value, {aggregate.op!r}, "
                f"{aggregate.null_policy!r})"
            )
            lines.append(
                f"    _partial = _agg_partial(state, {aggregate.op!r}, "
                f"{aggregate.null_policy!r}, {aggregate.data_type!r})"
            )
            lines.append(f"    _trace(ctx, {aggregate.agg_id!r}, _partial)")
            lines.append("    return state")
            lines.append("")
            aggregate_specs[aggregate.agg_id] = {
                "name": aggregate.name,
                "op": aggregate.op,
                "data_type": aggregate.data_type,
                "null_policy": aggregate.null_policy,
                "input_node_id": aggregate.input_expr.node_id,
            }

    lines += [
        "EXPR_FUNCTIONS = {",
    ]
    for node in nodes:
        lines.append(f"    {node.node_id!r}: {name_by_id[node.node_id]},")
    lines.append("}")
    lines.append("OPERATOR_FUNCTIONS = {")
    for operator in plan.operators:
        if operator.kind in ("filter", "project"):
            lines.append(
                f"    {operator.operator_id!r}: "
                f"{operator_function_names[operator.operator_id]},"
            )
    lines.append("}")
    lines.append("STAGE_FUNCTIONS = {")
    for stage in stages:
        if stage.kind == "fused_filter_project":
            lines.append(f"    {stage.stage_id!r}: {fused_stage_map[stage.stage_id]},")
        elif stage.kind in ("filter", "project"):
            lines.append(
                f"    {stage.stage_id!r}: "
                f"{operator_function_names[stage.operator_ids[0]]},"
            )
    lines.append("}")
    lines.append("AGG_ACCUMULATORS = {")
    for aggregate_id, function_name in aggregate_function_names.items():
        lines.append(f"    {aggregate_id!r}: {function_name},")
    lines.append("}")
    lines.append(f"AGGREGATE_SPECS = {aggregate_specs!r}")
    lines.append("")
    return "\n".join(lines) + "\n"


@dataclass
class CompiledProgram:
    plan: Plan
    source: str
    namespace: Dict[str, Any]
    stages: List[FusionStage]
    source_path: Optional[str] = None

    def get(self, name: str) -> Any:
        try:
            return self.namespace[name]
        except KeyError as exc:
            raise ExecutionError(f"compiled source is missing symbol {name}") from exc

    def expr_function(self, node_id: str):
        functions = self.get("EXPR_FUNCTIONS")
        try:
            return functions[node_id]
        except KeyError as exc:
            raise ExecutionError(f"compiled source has no function for node {node_id}") from exc

    def counter(self, trace: bool = True):
        return self.get("EvalCounter")(trace=trace)


def compile_plan(
    plan: Plan,
    *,
    stages: Optional[List[FusionStage]] = None,
    source_path: Optional[str] = None,
) -> CompiledProgram:
    if stages is None:
        stages = build_fusion_stages(plan)
    source = generate_source(plan, stages)
    filename = source_path or f"<compiled:{plan.plan_id}>"
    namespace: Dict[str, Any] = {
        "__name__": f"_forest_compiled_memory_{next(_MODULE_COUNTER)}",
        "__file__": filename,
    }
    try:
        code = compile(source, filename, "exec")
        exec(code, namespace)
    except Exception as exc:
        if isinstance(exc, ExecutionError):
            raise
        raise ExecutionError(f"failed to compile plan source: {exc}") from exc
    program = CompiledProgram(
        plan=plan,
        source=source,
        namespace=namespace,
        stages=stages,
        source_path=source_path,
    )
    if source_path is not None:
        write_compiled_source(program, source_path)
    return program


def write_compiled_source(program: CompiledProgram, path: str) -> str:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(program.source)
    program.source_path = path
    return path


def load_compiled_source(
    path: str,
    plan: Plan,
    *,
    stages: Optional[List[FusionStage]] = None,
) -> CompiledProgram:
    if stages is None:
        stages = build_fusion_stages(plan)
    absolute = os.path.abspath(path)
    module_name = f"_forest_compiled_file_{next(_MODULE_COUNTER)}"
    spec = importlib.util.spec_from_file_location(module_name, absolute)
    if spec is None or spec.loader is None:
        raise ExecutionError(f"cannot create import spec for compiled source {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise ExecutionError(f"failed to load compiled source {path}: {exc}") from exc
    namespace = dict(module.__dict__)
    if namespace.get("PLAN_ID") != plan.plan_id:
        raise ExecutionError(
            f"compiled source plan id {namespace.get('PLAN_ID')!r} does not match {plan.plan_id!r}"
        )
    with open(absolute, "r", encoding="utf-8") as handle:
        source = handle.read()
    return CompiledProgram(
        plan=plan,
        source=source,
        namespace=namespace,
        stages=stages,
        source_path=absolute,
    )
