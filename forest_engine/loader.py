"""JSON plan/data loading and strict semantic validation."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .errors import DataError, PlanError
from .model import (
    AggregateSpec,
    ColumnSpec,
    Dataset,
    ExprNode,
    Operator,
    Plan,
    ProjectionItem,
)

DATA_TYPE_ALIASES = {
    "int": "int",
    "integer": "int",
    "i32": "int",
    "i64": "int",
    "long": "int",
    "float": "float",
    "double": "float",
    "real": "float",
    "f32": "float",
    "f64": "float",
    "bool": "bool",
    "boolean": "bool",
    "string": "string",
    "str": "string",
    "text": "string",
}

NULL_SEMANTICS_ALIASES = {
    "propagate": "propagate",
    "propagation": "propagate",
    "three_valued": "three_valued",
    "three-valued": "three_valued",
    "three_value": "three_valued",
    "sql": "three_valued",
    "3vl": "three_valued",
    "never_null": "never_null",
    "never-null": "never_null",
    "non_null": "never_null",
    "strict": "strict",
    "source": "source",
    "source_declared": "source",
}

EXPR_KIND_ALIASES = {
    "column": "column",
    "col": "column",
    "column_ref": "column",
    "reference": "column",
    "int_const": "int_const",
    "const_int": "int_const",
    "integer_const": "int_const",
    "int_literal": "int_const",
    "float_const": "float_const",
    "const_float": "float_const",
    "float_literal": "float_const",
    "string_const": "string_const",
    "const_string": "string_const",
    "string_literal": "string_const",
    "bool_const": "bool_const",
    "const_bool": "bool_const",
    "boolean_const": "bool_const",
    "const": "const",
    "literal": "const",
    "compare": "compare",
    "comparison": "compare",
    "cmp": "compare",
    "arith": "arith",
    "arithmetic": "arith",
    "math": "arith",
    "logic": "logic",
    "logical": "logic",
    "bool_op": "logic",
    "and": "logic",
    "or": "logic",
    "not": "logic",
    "add": "arith",
    "sub": "arith",
    "mul": "arith",
    "div": "arith",
    "mod": "arith",
    "null_check": "null_check",
    "is_null": "null_check",
    "is_not_null": "null_check",
    "null_test": "null_check",
}

COMPARE_OP_ALIASES = {
    "eq": "eq",
    "==": "eq",
    "=": "eq",
    "equal": "eq",
    "ne": "ne",
    "!=": "ne",
    "<>": "ne",
    "not_equal": "ne",
    "lt": "lt",
    "<": "lt",
    "le": "le",
    "<=": "le",
    "lte": "le",
    "gt": "gt",
    ">": "gt",
    "ge": "ge",
    ">=": "ge",
    "gte": "ge",
}

ARITH_OP_ALIASES = {
    "+": "+",
    "add": "+",
    "plus": "+",
    "-": "-",
    "sub": "-",
    "subtract": "-",
    "minus": "-",
    "*": "*",
    "mul": "*",
    "multiply": "*",
    "/": "/",
    "div": "/",
    "divide": "/",
    "%": "%",
    "mod": "%",
    "remainder": "%",
}

LOGIC_OP_ALIASES = {
    "and": "and",
    "&&": "and",
    "all": "and",
    "or": "or",
    "||": "or",
    "any": "or",
    "not": "not",
    "!": "not",
}

NULL_CHECK_OP_ALIASES = {
    "is_null": "is_null",
    "isnull": "is_null",
    "null": "is_null",
    "is_not_null": "is_not_null",
    "not_null": "is_not_null",
    "notnull": "is_not_null",
}


def _require(raw: Dict[str, Any], keys: Iterable[str], path: str, what: str) -> Any:
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    names = "/".join(keys)
    raise PlanError(f"missing {what} declaration ({names})", path=path)


def _normalize_data_type(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise PlanError("data_type must be a string", path=path)
    normalized = DATA_TYPE_ALIASES.get(value.lower())
    if normalized is None:
        raise PlanError(f"unsupported data_type {value!r}", path=path)
    return normalized


def _normalize_null_semantics(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise PlanError("null_semantics must be a string", path=path)
    normalized = NULL_SEMANTICS_ALIASES.get(value.lower())
    if normalized is None:
        raise PlanError(f"unsupported null_semantics {value!r}", path=path)
    return normalized


def _parse_schema(raw: Any, path: str, *, data_schema: bool = False) -> Dict[str, ColumnSpec]:
    error_type = DataError if data_schema else PlanError
    if not isinstance(raw, dict) or not raw:
        raise error_type("schema must be a non-empty object", path=path)
    result: Dict[str, ColumnSpec] = {}
    for name, declaration in raw.items():
        item_path = f"{path}.{name}"
        if not isinstance(name, str) or not name:
            raise error_type("column name must be a non-empty string", path=path)
        if not isinstance(declaration, dict):
            raise error_type(
                "column declaration must include data_type and nullable",
                path=item_path,
            )
        dtype_raw = _require(
            declaration, ("data_type", "dtype", "type"), item_path, "data_type"
        )
        try:
            dtype = _normalize_data_type(dtype_raw, item_path)
        except PlanError as exc:
            if data_schema:
                raise DataError(exc.message, path=exc.path) from exc
            raise
        if "nullable" not in declaration or not isinstance(declaration["nullable"], bool):
            raise error_type("missing boolean nullable declaration", path=item_path)
        result[name] = ColumnSpec(name=name, data_type=dtype, nullable=declaration["nullable"])
    return result


def _schema_dict(schema: Dict[str, ColumnSpec]) -> Dict[str, Dict[str, Any]]:
    return {
        name: {"data_type": col.data_type, "nullable": col.nullable}
        for name, col in schema.items()
    }


def _schemas_equal(left: Dict[str, ColumnSpec], right: Dict[str, ColumnSpec]) -> bool:
    return _schema_dict(left) == _schema_dict(right)


def _parse_compare_op(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise PlanError("compare op must be a string", path=path)
    normalized = COMPARE_OP_ALIASES.get(value.lower())
    if normalized is None:
        raise PlanError(f"unsupported comparison op {value!r}", path=path)
    return normalized


def _parse_arith_op(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise PlanError("arithmetic op must be a string", path=path)
    normalized = ARITH_OP_ALIASES.get(value.lower())
    if normalized is None:
        raise PlanError(f"unsupported arithmetic op {value!r}", path=path)
    return normalized


def _parse_logic_op(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise PlanError("logic op must be a string", path=path)
    normalized = LOGIC_OP_ALIASES.get(value.lower())
    if normalized is None:
        raise PlanError(f"unsupported logic op {value!r}", path=path)
    return normalized


def _parse_null_check_op(value: Any, path: str) -> str:
    if not isinstance(value, str):
        raise PlanError("null-check op must be a string", path=path)
    normalized = NULL_CHECK_OP_ALIASES.get(value.lower())
    if normalized is None:
        raise PlanError(f"unsupported null-check op {value!r}", path=path)
    return normalized


def _numeric(dtype: str) -> bool:
    return dtype in ("int", "float")


def _comparable(left: str, right: str, op: str) -> bool:
    if _numeric(left) and _numeric(right):
        return True
    if left == right == "string":
        return True
    if left == right == "bool":
        return op in ("eq", "ne")
    return False


class _ExprParser:
    def __init__(
        self,
        schema: Dict[str, ColumnSpec],
        node_ids: Dict[str, str],
        aggregate_ids: set,
    ):
        self.schema = schema
        self.node_ids = node_ids
        self.aggregate_ids = aggregate_ids

    def parse(self, raw: Any, path: str) -> ExprNode:
        if not isinstance(raw, dict):
            raise PlanError("expression node must be an object", path=path)

        node_id = _require(raw, ("id", "node_id"), path, "node id")
        if not isinstance(node_id, str) or not node_id:
            raise PlanError("node id must be a non-empty string", path=path)
        if node_id in self.node_ids or node_id in self.aggregate_ids:
            raise PlanError(f"duplicate expression node id {node_id!r}", path=path)
        # Reserve before descending so the same id cannot be reused by a child.
        self.node_ids[node_id] = "pending"

        kind_value = _require(
            raw, ("kind", "node_type", "expr_type", "type"), path, "expression kind"
        )
        if not isinstance(kind_value, str):
            raise PlanError("expression kind must be a string", path=path)
        kind_text = kind_value.lower()
        kind = EXPR_KIND_ALIASES.get(kind_text)
        if kind is None:
            raise PlanError(f"unsupported expression kind {kind_value!r}", path=path)
        if kind_text in ("and", "or", "not") and "op" not in raw:
            raw = dict(raw)
            raw["op"] = kind_text
        elif kind_text in ("add", "sub", "mul", "div", "mod") and "op" not in raw:
            raw = dict(raw)
            raw["op"] = kind_text
        elif kind_text == "is_null" and "op" not in raw:
            raw = dict(raw)
            raw["op"] = "is_null"
        elif kind_text == "is_not_null" and "op" not in raw:
            raw = dict(raw)
            raw["op"] = "is_not_null"

        dtype_raw = _require(
            raw, ("data_type", "dtype", "result_type"), path, "data_type"
        )
        dtype = _normalize_data_type(dtype_raw, path)
        null_raw = _require(
            raw, ("null_semantics", "null_behavior", "null_mode"), path, "null_semantics"
        )
        null_semantics = _normalize_null_semantics(null_raw, path)
        nullable = raw.get("nullable")
        if nullable is not None and not isinstance(nullable, bool):
            raise PlanError("nullable must be boolean when supplied", path=path)

        node = ExprNode(
            node_id=node_id,
            kind=kind,
            data_type=dtype,
            null_semantics=null_semantics,
            nullable=nullable,
        )

        if kind == "column":
            name = _require(raw, ("name", "column", "ref"), path, "column name")
            if not isinstance(name, str) or not name:
                raise PlanError("column name must be a non-empty string", path=path)
            if name not in self.schema:
                raise PlanError(f"unknown column {name!r}", path=path)
            spec = self.schema[name]
            if spec.data_type != dtype:
                raise PlanError(
                    f"column {name!r} declares {dtype}, source schema is {spec.data_type}",
                    path=path,
                )
            if nullable is not None and nullable != spec.nullable:
                raise PlanError(
                    f"column {name!r} nullable declaration conflicts with source schema",
                    path=path,
                )
            if null_semantics not in ("source", "propagate", "never_null", "strict"):
                raise PlanError(
                    "column null_semantics must be source/propagate/never_null/strict",
                    path=path,
                )
            if null_semantics == "never_null" and spec.nullable:
                raise PlanError(
                    f"nullable column {name!r} cannot declare never_null",
                    path=path,
                )
            node.name = name
            node.nullable = spec.nullable
        elif kind in ("int_const", "float_const", "string_const", "bool_const", "const"):
            value = _require(raw, ("value", "literal"), path, "constant value")
            if kind == "int_const":
                if dtype != "int" or isinstance(value, bool) or not isinstance(value, int):
                    raise PlanError("int_const requires an integer literal and int data_type", path=path)
            elif kind == "float_const":
                if dtype != "float" or isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise PlanError(
                        "float_const requires a numeric literal and float data_type",
                        path=path,
                    )
                value = float(value)
            elif kind == "string_const":
                if dtype != "string" or not isinstance(value, str):
                    raise PlanError("string_const requires a string literal and string data_type", path=path)
            elif kind == "bool_const":
                if dtype != "bool" or not isinstance(value, bool):
                    raise PlanError("bool_const requires a boolean literal and bool data_type", path=path)
            else:
                if dtype == "int":
                    if isinstance(value, bool) or not isinstance(value, int):
                        raise PlanError("int const literal does not match declared int type", path=path)
                elif dtype == "float":
                    if isinstance(value, bool) or not isinstance(value, (int, float)):
                        raise PlanError("float const literal does not match declared float type", path=path)
                    value = float(value)
                elif dtype == "string":
                    if not isinstance(value, str):
                        raise PlanError("string const literal does not match declared string type", path=path)
                elif dtype == "bool":
                    if not isinstance(value, bool):
                        raise PlanError("bool const literal does not match declared bool type", path=path)
                else:
                    raise PlanError(f"unsupported constant type {dtype}", path=path)
            if null_semantics not in ("never_null", "propagate"):
                raise PlanError("constant null_semantics must be never_null", path=path)
            node.value = value
        elif kind == "compare":
            op = _parse_compare_op(_require(raw, ("op",), path, "comparison op"), f"{path}.op")
            if dtype != "bool":
                raise PlanError("comparison data_type must be bool", path=path)
            if null_semantics not in ("propagate", "three_valued", "strict", "never_null"):
                raise PlanError(
                    "comparison null_semantics must be propagate/three_valued/strict/never_null",
                    path=path,
                )
            args = self._parse_operands(raw, path, exact=2)
            if not _comparable(args[0].data_type, args[1].data_type, op):
                raise PlanError(
                    f"comparison operands {args[0].data_type}/{args[1].data_type} are not comparable",
                    path=path,
                )
            node.op = op
            node.args = args
        elif kind == "arith":
            op = _parse_arith_op(_require(raw, ("op",), path, "arithmetic op"), f"{path}.op")
            args = self._parse_operands(raw, path, exact=2)
            if not _numeric(args[0].data_type) or not _numeric(args[1].data_type):
                raise PlanError("arithmetic operands must be numeric", path=path)
            expected = "float" if op == "/" or "float" in (
                args[0].data_type,
                args[1].data_type,
            ) else "int"
            if dtype != expected:
                raise PlanError(
                    f"arithmetic result must be {expected}, got {dtype}",
                    path=path,
                )
            if null_semantics not in ("propagate", "strict", "never_null"):
                raise PlanError(
                    "arithmetic null_semantics must be propagate/strict/never_null",
                    path=path,
                )
            node.op = op
            node.args = args
        elif kind == "logic":
            op = _parse_logic_op(_require(raw, ("op",), path, "logic op"), f"{path}.op")
            if dtype != "bool":
                raise PlanError("logic data_type must be bool", path=path)
            if null_semantics not in ("three_valued", "propagate", "strict", "never_null"):
                raise PlanError(
                    "logic null_semantics must be three_valued/propagate/strict/never_null",
                    path=path,
                )
            args = self._parse_operands(
                raw, path, exact=1 if op == "not" else None, minimum=1 if op != "not" else 1
            )
            if any(arg.data_type != "bool" for arg in args):
                raise PlanError("logic operands must have bool data_type", path=path)
            node.op = op
            node.args = args
        elif kind == "null_check":
            op_raw = raw.get("op", "is_null")
            op = _parse_null_check_op(op_raw, f"{path}.op")
            if dtype != "bool":
                raise PlanError("null-check data_type must be bool", path=path)
            if null_semantics != "never_null":
                raise PlanError("null-check null_semantics must be never_null", path=path)
            args = self._parse_operands(raw, path, exact=1)
            node.op = op
            node.args = args
        else:
            raise PlanError(f"unhandled expression kind {kind}", path=path)

        self.node_ids[node_id] = kind
        return node

    def _parse_operands(
        self,
        raw: Dict[str, Any],
        path: str,
        *,
        exact: Optional[int] = None,
        minimum: Optional[int] = None,
    ) -> List[ExprNode]:
        if "args" in raw:
            raw_args = raw["args"]
            args_path = f"{path}.args"
        elif "operands" in raw:
            raw_args = raw["operands"]
            args_path = f"{path}.operands"
        elif "left" in raw or "right" in raw:
            if "left" not in raw or "right" not in raw:
                raise PlanError("both left and right operands are required", path=path)
            raw_args = [raw["left"], raw["right"]]
            args_path = path
        elif "arg" in raw:
            raw_args = [raw["arg"]]
            args_path = f"{path}.arg"
        elif "operand" in raw:
            raw_args = [raw["operand"]]
            args_path = f"{path}.operand"
        else:
            raise PlanError("missing expression operands (args)", path=path)
        if not isinstance(raw_args, list) or not raw_args:
            raise PlanError("expression operands must be a non-empty array", path=args_path)
        if exact is not None and len(raw_args) != exact:
            raise PlanError(f"expression requires exactly {exact} operand(s)", path=args_path)
        if minimum is not None and len(raw_args) < minimum:
            raise PlanError(f"expression requires at least {minimum} operand(s)", path=args_path)
        return [
            self.parse(arg, f"{args_path}[{index}]")
            for index, arg in enumerate(raw_args)
        ]


def _parse_group_by(raw: Any, schema: Dict[str, ColumnSpec], path: str) -> List[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise PlanError("group_by must be an array", path=path)
    result: List[str] = []
    for index, item in enumerate(raw):
        item_path = f"{path}[{index}]"
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = _require(item, ("column", "name"), item_path, "group-by column")
        else:
            raise PlanError("group_by item must be a column name", path=item_path)
        if not isinstance(name, str) or not name:
            raise PlanError("group_by column must be a non-empty string", path=item_path)
        if name in result:
            raise PlanError(f"duplicate group-by column {name!r}", path=item_path)
        result.append(name)
    return result


def _parse_aggregate(
    raw: Any,
    schema: Dict[str, ColumnSpec],
    path: str,
    expr_parser: _ExprParser,
    aggregate_ids: set,
) -> AggregateSpec:
    if not isinstance(raw, dict):
        raise PlanError("aggregate declaration must be an object", path=path)
    agg_id = _require(raw, ("id", "agg_id", "node_id"), path, "aggregate id")
    if not isinstance(agg_id, str) or not agg_id:
        raise PlanError("aggregate id must be a non-empty string", path=path)
    if agg_id in aggregate_ids or agg_id in expr_parser.node_ids:
        raise PlanError(f"duplicate aggregate/expression id {agg_id!r}", path=path)
    name = _require(raw, ("name", "output"), path, "aggregate name")
    if not isinstance(name, str) or not name:
        raise PlanError("aggregate name must be a non-empty string", path=path)
    op_raw = _require(raw, ("op", "aggregate", "function"), path, "aggregate op")
    if not isinstance(op_raw, str):
        raise PlanError("aggregate op must be a string", path=path)
    op = op_raw.lower()
    op_aliases = {
        "count": "count",
        "cnt": "count",
        "sum": "sum",
        "total": "sum",
        "avg": "avg",
        "mean": "avg",
        "average": "avg",
        "min": "min",
        "max": "max",
    }
    op = op_aliases.get(op)
    if op is None:
        raise PlanError(f"unsupported aggregate op {op_raw!r}", path=path)

    input_raw = _require(raw, ("input", "expr", "expression"), path, "aggregate input expression")
    input_expr = expr_parser.parse(input_raw, f"{path}.input")
    if op in ("count", "sum", "avg", "min", "max") and not _numeric(input_expr.data_type):
        if op != "count":
            raise PlanError(f"aggregate {op} input must be numeric", path=path)

    dtype = _normalize_data_type(
        _require(raw, ("data_type", "dtype"), path, "aggregate data_type"),
        path,
    )
    policy_raw = _require(
        raw, ("null_policy", "null_semantics"), path, "aggregate null_policy"
    )
    if not isinstance(policy_raw, str):
        raise PlanError("aggregate null_policy must be a string", path=path)
    policy_text = policy_raw.lower().replace("-", "_")
    policy_aliases = {
        "count_non_null": "count_non_null",
        "non_null": "count_non_null",
        "ignore_nulls": "count_non_null",
        "skip": "skip",
        "skip_null": "skip",
        "skip_nulls": "skip",
        "ignore_null": "skip",
        "empty_zero": "empty_zero",
        "zero_on_empty": "empty_zero",
        "propagate": "propagate",
        "count_rows": "count_rows",
        "rows": "count_rows",
        "all_rows": "count_rows",
    }
    policy = policy_aliases.get(policy_text)
    if policy is None:
        raise PlanError(f"unsupported aggregate null_policy {policy_raw!r}", path=path)

    if op == "count":
        if dtype != "int":
            raise PlanError("count aggregate data_type must be int", path=path)
        if policy not in ("count_non_null", "count_rows"):
            raise PlanError(
                "count null_policy must be count_non_null or count_rows", path=path
            )
    elif op == "sum":
        if dtype != input_expr.data_type:
            raise PlanError(
                f"sum result type {dtype} must match input type {input_expr.data_type}",
                path=path,
            )
        if policy not in ("skip", "empty_zero", "propagate"):
            raise PlanError(
                "sum null_policy must be skip/empty_zero/propagate", path=path
            )
    elif op == "avg":
        if dtype != "float":
            raise PlanError("avg aggregate data_type must be float", path=path)
        if policy not in ("skip", "propagate"):
            raise PlanError("avg null_policy must be skip or propagate", path=path)
    else:
        if dtype != input_expr.data_type:
            raise PlanError(
                f"{op} result type {dtype} must match input type {input_expr.data_type}",
                path=path,
            )
        if policy not in ("skip", "propagate"):
            raise PlanError(f"{op} null_policy must be skip or propagate", path=path)

    aggregate_ids.add(agg_id)
    return AggregateSpec(
        agg_id=agg_id,
        name=name,
        op=op,
        input_expr=input_expr,
        data_type=dtype,
        null_policy=policy,
    )


def _parse_operator(
    raw: Any,
    path: str,
    schema: Dict[str, ColumnSpec],
    expr_parser: _ExprParser,
    aggregate_ids: set,
) -> Tuple[Operator, Dict[str, ColumnSpec]]:
    if not isinstance(raw, dict):
        raise PlanError("operator declaration must be an object", path=path)
    operator_id = _require(raw, ("id", "operator_id"), path, "operator id")
    if not isinstance(operator_id, str) or not operator_id:
        raise PlanError("operator id must be a non-empty string", path=path)
    kind_raw = _require(raw, ("kind", "operator", "type"), path, "operator kind")
    if not isinstance(kind_raw, str):
        raise PlanError("operator kind must be a string", path=path)
    kind = kind_raw.lower()
    if kind not in ("filter", "project", "aggregate"):
        raise PlanError(f"unsupported operator kind {kind_raw!r}", path=path)
    input_name = raw.get("input", "source")
    if not isinstance(input_name, str) or not input_name:
        raise PlanError("operator input must be a non-empty string", path=f"{path}.input")

    if kind == "filter":
        predicate_raw = _require(
            raw, ("predicate", "condition", "where", "expr"), path, "filter predicate"
        )
        predicate = expr_parser.parse(predicate_raw, f"{path}.predicate")
        if predicate.data_type != "bool":
            raise PlanError("filter predicate data_type must be bool", path=f"{path}.predicate")
        operator = Operator(
            operator_id=operator_id, kind=kind, input=input_name, predicate=predicate
        )
        return operator, schema

    if kind == "project":
        outputs_raw = _require(
            raw, ("outputs", "projection", "columns"), path, "projection outputs"
        )
        if isinstance(outputs_raw, dict):
            outputs_raw = [
                {"name": name, "expr": expression}
                for name, expression in outputs_raw.items()
            ]
        if not isinstance(outputs_raw, list) or not outputs_raw:
            raise PlanError("projection outputs must be a non-empty array/object", path=path)
        outputs: List[ProjectionItem] = []
        output_schema: Dict[str, ColumnSpec] = {}
        for index, output_raw in enumerate(outputs_raw):
            item_path = f"{path}.outputs[{index}]"
            if not isinstance(output_raw, dict):
                raise PlanError("projection output must be an object", path=item_path)
            name = _require(output_raw, ("name", "output", "column"), item_path, "output name")
            expression_raw = _require(
                output_raw, ("expr", "expression", "value"), item_path, "output expression"
            )
            if not isinstance(name, str) or not name:
                raise PlanError("projection output name must be a non-empty string", path=item_path)
            if name in output_schema:
                raise PlanError(f"duplicate projection output {name!r}", path=item_path)
            expression = expr_parser.parse(expression_raw, f"{item_path}.expr")
            outputs.append(ProjectionItem(name=name, expr=expression))
            output_schema[name] = ColumnSpec(
                name=name,
                data_type=expression.data_type,
                nullable=expression.null_semantics != "never_null",
            )
        operator = Operator(
            operator_id=operator_id,
            kind=kind,
            input=input_name,
            outputs=outputs,
        )
        return operator, output_schema

    group_by = _parse_group_by(raw.get("group_by", []), schema, f"{path}.group_by")
    for name in group_by:
        if name not in schema:
            raise PlanError(f"unknown group-by column {name!r}", path=f"{path}.group_by")
    aggregates_raw = _require(
        raw, ("aggregates", "aggregations", "measures"), path, "aggregate declarations"
    )
    if not isinstance(aggregates_raw, list) or not aggregates_raw:
        raise PlanError("aggregates must be a non-empty array", path=path)
    aggregates: List[AggregateSpec] = []
    names = set()
    for index, aggregate_raw in enumerate(aggregates_raw):
        aggregate = _parse_aggregate(
            aggregate_raw,
            schema,
            f"{path}.aggregates[{index}]",
            expr_parser,
            aggregate_ids,
        )
        if aggregate.name in names:
            raise PlanError(
                f"duplicate aggregate output {aggregate.name!r}",
                path=f"{path}.aggregates[{index}]",
            )
        names.add(aggregate.name)
        aggregates.append(aggregate)
    operator = Operator(
        operator_id=operator_id,
        kind=kind,
        input=input_name,
        group_by=group_by,
        aggregates=aggregates,
    )
    return operator, schema


def _synthetic_operators(raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    operators: List[Dict[str, Any]] = []
    if "filter" in raw:
        operators.append(
            {
                "id": raw.get("filter_operator_id", "filter_1"),
                "kind": "filter",
                "predicate": raw["filter"],
            }
        )
    projection_raw = raw.get("projection", raw.get("project"))
    if projection_raw is not None:
        if isinstance(projection_raw, dict) and "outputs" in projection_raw:
            outputs = projection_raw["outputs"]
        elif isinstance(projection_raw, dict) and "outputs" not in projection_raw:
            outputs = [
                {"name": name, "expr": expression}
                for name, expression in projection_raw.items()
            ]
        else:
            outputs = projection_raw
        operators.append(
            {
                "id": raw.get("projection_operator_id", "project_1"),
                "kind": "project",
                "outputs": outputs,
            }
        )
    aggregation_raw = raw.get("aggregate", raw.get("aggregation"))
    if aggregation_raw is not None:
        if not isinstance(aggregation_raw, dict):
            raise PlanError("aggregate shorthand must be an object", path="aggregate")
        item = dict(aggregation_raw)
        item.setdefault("id", raw.get("aggregate_operator_id", "aggregate_1"))
        item.setdefault("kind", "aggregate")
        operators.append(item)
    return operators


def load_plan(
    raw: Any,
    *,
    schema: Optional[Dict[str, Any]] = None,
    batch_size: Optional[int] = None,
) -> Plan:
    """Load, type-check, and annotate a plan.

    ``schema`` may be supplied by the caller when the plan stores data schema
    separately. Every expression node still must declare data_type and
    null_semantics itself.
    """

    if not isinstance(raw, dict):
        raise PlanError("plan must be a JSON object", path="$")
    plan_id = raw.get("plan_id", raw.get("id", "plan"))
    if not isinstance(plan_id, str) or not plan_id:
        raise PlanError("plan_id must be a non-empty string", path="$.plan_id")

    plan_schema_raw = raw.get("schema", raw.get("source_schema"))
    plan_schema = None
    if plan_schema_raw is not None:
        plan_schema = _parse_schema(plan_schema_raw, "$.schema")
    if schema is not None:
        supplied = (
            _parse_schema(schema, "$.dataset_schema")
            if not (
                schema
                and all(isinstance(value, ColumnSpec) for value in schema.values())
            )
            else schema
        )
        if plan_schema is None:
            plan_schema = supplied
        elif not _schemas_equal(plan_schema, supplied):
            raise PlanError("plan schema does not match dataset schema", path="$.schema")
    if plan_schema is None:
        raise PlanError(
            "missing source schema (plan.schema or dataset schema is required)",
            path="$.schema",
        )

    plan_batch_size = raw.get("batch_size", 16)
    if batch_size is not None:
        plan_batch_size = batch_size
    if isinstance(plan_batch_size, bool) or not isinstance(plan_batch_size, int):
        raise PlanError("batch_size must be a positive integer", path="$.batch_size")
    if plan_batch_size <= 0:
        raise PlanError("batch_size must be greater than zero", path="$.batch_size")

    operators_raw = raw.get("operators")
    if operators_raw is None:
        operators_raw = _synthetic_operators(raw)
    if not isinstance(operators_raw, list) or not operators_raw:
        raise PlanError("plan requires at least one operator", path="$.operators")

    source_name = raw.get("source", "source")
    if not isinstance(source_name, str) or not source_name:
        raise PlanError("source name must be a non-empty string", path="$.source")

    node_ids: Dict[str, str] = {}
    aggregate_ids: set = set()
    operators: List[Operator] = []
    operator_ids = set()
    current_schema = plan_schema
    previous_id: Optional[str] = None
    aggregate_seen = False

    for index, operator_raw in enumerate(operators_raw):
        path = f"$.operators[{index}]"
        if not isinstance(operator_raw, dict):
            raise PlanError("operator declaration must be an object", path=path)
        operator_id = operator_raw.get("id", operator_raw.get("operator_id"))
        if operator_id is None:
            raise PlanError("missing operator id", path=path)
        if operator_id in operator_ids:
            raise PlanError(f"duplicate operator id {operator_id!r}", path=path)
        explicit_input = operator_raw.get("input")
        expected_input = source_name if previous_id is None else previous_id
        if explicit_input is None:
            operator_raw = dict(operator_raw)
            operator_raw["input"] = expected_input
        elif explicit_input != expected_input:
            raise PlanError(
                f"operator input {explicit_input!r} must be {expected_input!r} for a linear pipeline",
                path=f"{path}.input",
            )
        if aggregate_seen:
            raise PlanError("aggregate must be the terminal operator", path=path)

        operator, next_schema = _parse_operator(
            operator_raw,
            path,
            current_schema,
            _ExprParser(current_schema, node_ids, aggregate_ids),
            aggregate_ids,
        )
        current_schema = next_schema
        operator_ids.add(operator.operator_id)
        operators.append(operator)
        previous_id = operator.operator_id
        if operator.kind == "aggregate":
            aggregate_seen = True

    return Plan(
        plan_id=plan_id,
        batch_size=plan_batch_size,
        schema=plan_schema,
        operators=operators,
        source_name=source_name,
    )


def _validate_value(value: Any, spec: ColumnSpec, path: str) -> None:
    if value is None:
        if not spec.nullable:
            raise DataError(f"non-nullable column {spec.name!r} contains null", path=path)
        return
    dtype = spec.data_type
    if dtype == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise DataError(
                f"column {spec.name!r} expects int, got {type(value).__name__}",
                path=path,
            )
    elif dtype == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise DataError(
                f"column {spec.name!r} expects numeric float-compatible value, got {type(value).__name__}",
                path=path,
            )
    elif dtype == "string":
        if not isinstance(value, str):
            raise DataError(
                f"column {spec.name!r} expects string, got {type(value).__name__}",
                path=path,
            )
    elif dtype == "bool":
        if not isinstance(value, bool):
            raise DataError(
                f"column {spec.name!r} expects bool, got {type(value).__name__}",
                path=path,
            )


def load_dataset(raw: Any, *, schema: Optional[Dict[str, Any]] = None) -> Dataset:
    if not isinstance(raw, dict):
        raise DataError("dataset must be a JSON object", path="$")
    dataset_id = raw.get("dataset_id", raw.get("id", "dataset"))
    if not isinstance(dataset_id, str) or not dataset_id:
        raise DataError("dataset_id must be a non-empty string", path="$.dataset_id")

    schema_raw = raw.get("schema")
    if schema_raw is None and schema is not None:
        schema_raw = schema
    if schema_raw is None:
        raise DataError("dataset requires a schema declaration", path="$.schema")
    parsed_schema = _parse_schema(schema_raw, "$.schema", data_schema=True)

    columns_raw = raw.get("columns")
    if not isinstance(columns_raw, dict):
        raise DataError("dataset columns must be an object", path="$.columns")
    extra = set(columns_raw) - set(parsed_schema)
    missing = set(parsed_schema) - set(columns_raw)
    if extra:
        raise DataError(f"dataset has undeclared columns: {sorted(extra)}", path="$.columns")
    if missing:
        raise DataError(f"dataset is missing columns: {sorted(missing)}", path="$.columns")

    lengths = {}
    for name, spec in parsed_schema.items():
        values = columns_raw[name]
        if not isinstance(values, list):
            raise DataError(f"column {name!r} must be an array", path=f"$.columns.{name}")
        lengths[name] = len(values)
        for index, value in enumerate(values):
            _validate_value(value, spec, f"$.columns.{name}[{index}]")
    row_counts = set(lengths.values())
    if len(row_counts) > 1:
        raise DataError("all dataset columns must have the same length", path="$.columns")

    return Dataset(
        dataset_id=dataset_id,
        schema=parsed_schema,
        columns={name: columns_raw[name] for name in parsed_schema},
    )


def load_json_file(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise DataError(f"cannot read JSON file: {exc}", path=path) from exc
    except json.JSONDecodeError as exc:
        raise DataError(f"invalid JSON: {exc}", path=path) from exc
