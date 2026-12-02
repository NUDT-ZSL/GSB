from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np

from .errors import ExprError, FoldError


NUMERIC_TYPES = {"int64", "float64"}
ALL_TYPES = {"int64", "float64", "bool"}


@dataclass
class Token:
    kind: str
    text: str
    start: int
    end: int
    value: Any = None


@dataclass
class ExprNode:
    kind: str
    span: tuple[int, int]
    node_id: int = -1
    op: str | None = None
    value: Any = None
    variable: str | None = None
    variable_type: str | None = None
    dtype: str | None = None
    const: bool = False
    null_semantics: str = "none"
    children: list["ExprNode"] = field(default_factory=list)
    folded_from_count: int | None = None


@dataclass(frozen=True)
class ExpressionSpec:
    expression_id: str
    text: str
    category: str | None = None


@dataclass
class FoldResult:
    original_root: ExprNode
    folded_root: ExprNode
    original_node_count: int
    folded_node_count: int
    fold_records: list[dict[str, Any]]
    node_records: list[dict[str, Any]]
    unfolded_variables: list[dict[str, Any]]
    benefit_status: str
    benefit_reason: str
    saved_evals_per_batch: int


@dataclass
class CompiledExpression:
    spec: ExpressionSpec
    schema: dict[str, str]
    original_root: ExprNode
    fold_result: FoldResult
    referenced_variables: dict[str, str]

    @property
    def folded_root(self) -> ExprNode:
        return self.fold_result.folded_root

    @property
    def signature(self) -> tuple[str, tuple[tuple[str, str], ...]]:
        return (
            self.spec.text,
            tuple(sorted(self.referenced_variables.items())),
        )


def normalize_dtype(value: str) -> str:
    normalized = str(value).strip().lower()
    mapping = {
        "int": "int64",
        "integer": "int64",
        "int32": "int64",
        "int64": "int64",
        "long": "int64",
        "float": "float64",
        "float32": "float64",
        "float64": "float64",
        "double": "float64",
        "bool": "bool",
        "boolean": "bool",
    }
    if normalized not in mapping:
        raise ValueError(f"unsupported dtype {value!r}")
    return mapping[normalized]


class Lexer:
    def __init__(self, text: str, expression_id: str) -> None:
        self.text = text
        self.expression_id = expression_id

    def tokenize(self) -> list[Token]:
        tokens: list[Token] = []
        text = self.text
        length = len(text)
        index = 0
        while index < length:
            char = text[index]
            if char.isspace():
                index += 1
                continue
            if char.isdigit() or (char == "." and index + 1 < length and text[index + 1].isdigit()):
                start = index
                has_dot = False
                if char == ".":
                    has_dot = True
                    index += 1
                while index < length and text[index].isdigit():
                    index += 1
                if index < length and text[index] == ".":
                    has_dot = True
                    index += 1
                    while index < length and text[index].isdigit():
                        index += 1
                if index < length and text[index] in "eE":
                    has_dot = True
                    exponent_start = index
                    index += 1
                    if index < length and text[index] in "+-":
                        index += 1
                    digits_start = index
                    while index < length and text[index].isdigit():
                        index += 1
                    if digits_start == index:
                        raise ExprError(
                            f"invalid numeric literal beginning at position {exponent_start}",
                            expression_id=self.expression_id,
                            position=exponent_start,
                            span=(start, index),
                        )
                raw = text[start:index]
                value = float(raw) if has_dot else int(raw)
                tokens.append(Token("number", raw, start, index, value))
                continue
            if char.isalpha() or char == "_":
                start = index
                index += 1
                while index < length and (text[index].isalnum() or text[index] in "_.'"):
                    index += 1
                raw = text[start:index]
                lowered = raw.lower()
                if lowered in {"and", "or", "not"}:
                    tokens.append(Token("op", raw, start, index, lowered))
                elif lowered in {"true", "false"}:
                    tokens.append(Token("bool", raw, start, index, lowered == "true"))
                else:
                    tokens.append(Token("ident", raw, start, index, raw))
                continue
            if index + 1 < length:
                pair = text[index : index + 2]
                if pair in {"<=", ">=", "==", "!=", "&&", "||"}:
                    tokens.append(Token("op", pair, index, index + 2, pair))
                    index += 2
                    continue
            if char in "+-*/<>!":
                tokens.append(Token("op", char, index, index + 1, char))
                index += 1
                continue
            if char == "(":
                tokens.append(Token("lparen", char, index, index + 1, char))
                index += 1
                continue
            if char == ")":
                tokens.append(Token("rparen", char, index, index + 1, char))
                index += 1
                continue
            if char == ",":
                tokens.append(Token("comma", char, index, index + 1, char))
                index += 1
                continue
            raise ExprError(
                f"unexpected character {char!r} at position {index}",
                expression_id=self.expression_id,
                position=index,
                span=(index, index + 1),
            )
        tokens.append(Token("eof", "", length, length))
        return tokens


class Parser:
    COMPARISONS = {"<", "<=", ">", ">=", "==", "!="}

    def __init__(self, text: str, expression_id: str) -> None:
        self.text = text
        self.expression_id = expression_id
        self.tokens = Lexer(text, expression_id).tokenize()
        self.index = 0

    def parse(self) -> ExprNode:
        if self.current.kind == "eof":
            raise ExprError(
                "expression is empty",
                expression_id=self.expression_id,
                position=0,
                span=(0, 0),
            )
        root = self.parse_or()
        if self.current.kind != "eof":
            raise ExprError(
                f"unexpected token {self.current.text!r}",
                expression_id=self.expression_id,
                position=self.current.start,
                span=(self.current.start, self.current.end),
            )
        assign_node_ids(root)
        return root

    @property
    def current(self) -> Token:
        return self.tokens[self.index]

    def advance(self) -> Token:
        token = self.current
        self.index += 1
        return token

    def match_op(self, *values: str) -> Token | None:
        if self.current.kind == "op" and self.current.value in values:
            return self.advance()
        return None

    def parse_or(self) -> ExprNode:
        node = self.parse_and()
        while self.match_op("or", "||") is not None:
            right = self.parse_and()
            node = ExprNode(
                kind="binary",
                op="or",
                span=(node.span[0], right.span[1]),
                children=[node, right],
            )
        return node

    def parse_and(self) -> ExprNode:
        node = self.parse_not()
        while self.match_op("and", "&&") is not None:
            right = self.parse_not()
            node = ExprNode(
                kind="binary",
                op="and",
                span=(node.span[0], right.span[1]),
                children=[node, right],
            )
        return node

    def parse_not(self) -> ExprNode:
        if (token := self.match_op("not", "!")) is not None:
            child = self.parse_not()
            return ExprNode(
                kind="unary",
                op="not",
                span=(token.start, child.span[1]),
                children=[child],
            )
        return self.parse_comparison()

    def parse_comparison(self) -> ExprNode:
        node = self.parse_additive()
        if self.current.kind == "op" and self.current.value in self.COMPARISONS:
            token = self.advance()
            right = self.parse_additive()
            node = ExprNode(
                kind="binary",
                op=token.value,
                span=(node.span[0], right.span[1]),
                children=[node, right],
            )
        return node

    def parse_additive(self) -> ExprNode:
        node = self.parse_multiplicative()
        while self.current.kind == "op" and self.current.value in {"+", "-"}:
            token = self.advance()
            right = self.parse_multiplicative()
            node = ExprNode(
                kind="binary",
                op=token.value,
                span=(node.span[0], right.span[1]),
                children=[node, right],
            )
        return node

    def parse_multiplicative(self) -> ExprNode:
        node = self.parse_unary()
        while self.current.kind == "op" and self.current.value in {"*", "/"}:
            token = self.advance()
            right = self.parse_unary()
            node = ExprNode(
                kind="binary",
                op=token.value,
                span=(node.span[0], right.span[1]),
                children=[node, right],
            )
        return node

    def parse_unary(self) -> ExprNode:
        if self.current.kind == "op" and self.current.value in {"+", "-"}:
            token = self.advance()
            child = self.parse_unary()
            return ExprNode(
                kind="unary",
                op=token.value,
                span=(token.start, child.span[1]),
                children=[child],
            )
        return self.parse_primary()

    def parse_primary(self) -> ExprNode:
        token = self.current
        if token.kind == "number":
            self.advance()
            dtype = "int64" if isinstance(token.value, int) else "float64"
            return ExprNode(
                kind="literal",
                value=token.value,
                dtype=dtype,
                const=True,
                null_semantics="none",
                span=(token.start, token.end),
            )
        if token.kind == "bool":
            self.advance()
            return ExprNode(
                kind="literal",
                value=token.value,
                dtype="bool",
                const=True,
                null_semantics="none",
                span=(token.start, token.end),
            )
        if token.kind == "ident":
            self.advance()
            if self.current.kind != "lparen":
                return ExprNode(
                    kind="variable",
                    variable=token.value,
                    span=(token.start, token.end),
                )
            open_token = self.advance()
            args: list[ExprNode] = []
            if self.current.kind == "rparen":
                close_token = self.advance()
            else:
                while True:
                    args.append(self.parse_or())
                    if self.current.kind == "comma":
                        self.advance()
                        continue
                    if self.current.kind == "rparen":
                        close_token = self.advance()
                        break
                    raise ExprError(
                        f"unclosed function call {token.text!r}",
                        expression_id=self.expression_id,
                        position=open_token.start,
                        span=(open_token.start, self.current.end),
                        extra={"opening_position": open_token.start},
                    )
            return ExprNode(
                kind="function",
                op=token.value.lower(),
                span=(token.start, close_token.end),
                children=args,
            )
        if token.kind == "lparen":
            open_token = self.advance()
            node = self.parse_or()
            if self.current.kind != "rparen":
                raise ExprError(
                    "unclosed parenthesis",
                    expression_id=self.expression_id,
                    position=open_token.start,
                    span=(open_token.start, self.current.end),
                    extra={"opening_position": open_token.start},
                )
            close_token = self.advance()
            node.span = (open_token.start, close_token.end)
            return node
        if token.kind == "eof":
            raise ExprError(
                "expected expression before end of input",
                expression_id=self.expression_id,
                position=token.start,
                span=(token.start, token.end),
            )
        raise ExprError(
            f"expected expression, found {token.text!r}",
            expression_id=self.expression_id,
            position=token.start,
            span=(token.start, token.end),
        )


def assign_node_ids(root: ExprNode) -> None:
    for index, node in enumerate(walk_preorder(root)):
        node.node_id = index


def walk_preorder(node: ExprNode) -> Iterable[ExprNode]:
    yield node
    for child in node.children:
        yield from walk_preorder(child)


def count_nodes(node: ExprNode) -> int:
    return sum(1 for _ in walk_preorder(node))


def _require_arity(node: ExprNode, expression_id: str, expected: int) -> None:
    if len(node.children) != expected:
        raise ExprError(
            f"function {node.op!r} expects {expected} arguments, got {len(node.children)}",
            expression_id=expression_id,
            node_id=node.node_id,
            position=node.span[0],
            span=node.span,
        )


def _promote_numeric(left: str, right: str) -> str:
    return "float64" if "float64" in {left, right} else "int64"


class TypeChecker:
    def __init__(self, expression_id: str, schema: dict[str, str]) -> None:
        self.expression_id = expression_id
        self.schema = schema

    def check(self, root: ExprNode) -> dict[str, str]:
        referenced: dict[str, str] = {}
        self._check_node(root, referenced)
        return referenced

    def _error(self, node: ExprNode, message: str) -> ExprError:
        return ExprError(
            message,
            expression_id=self.expression_id,
            node_id=node.node_id,
            position=node.span[0],
            span=node.span,
        )

    def _check_node(self, node: ExprNode, referenced: dict[str, str]) -> None:
        if node.kind == "literal":
            if node.dtype not in ALL_TYPES:
                raise self._error(node, f"invalid literal type {node.dtype!r}")
            node.const = True
            node.null_semantics = "none"
            return
        if node.kind == "variable":
            if node.variable not in self.schema:
                raise self._error(node, f"unknown column {node.variable!r}")
            dtype = normalize_dtype(self.schema[node.variable])
            node.variable_type = dtype
            node.dtype = dtype
            node.const = False
            node.null_semantics = "value_or_null"
            referenced[node.variable] = dtype
            return
        for child in node.children:
            self._check_node(child, referenced)
        if node.kind == "unary":
            self._check_unary(node)
            return
        if node.kind == "binary":
            self._check_binary(node)
            return
        if node.kind == "function":
            self._check_function(node)
            return
        raise self._error(node, f"unknown expression node kind {node.kind!r}")

    def _check_unary(self, node: ExprNode) -> None:
        child = node.children[0]
        if node.op in {"+", "-"}:
            if child.dtype not in NUMERIC_TYPES:
                raise self._error(node, f"operator {node.op!r} requires a numeric operand")
            node.dtype = child.dtype
        elif node.op == "not":
            if child.dtype != "bool":
                raise self._error(node, "logical not requires a boolean operand")
            node.dtype = "bool"
        else:
            raise self._error(node, f"unknown unary operator {node.op!r}")
        node.const = child.const
        node.null_semantics = "propagate"

    def _check_binary(self, node: ExprNode) -> None:
        left, right = node.children
        if node.op in {"+", "-", "*", "/"}:
            if left.dtype not in NUMERIC_TYPES or right.dtype not in NUMERIC_TYPES:
                raise self._error(node, f"operator {node.op!r} requires numeric operands")
            if node.op == "/":
                node.dtype = "float64"
            else:
                node.dtype = _promote_numeric(left.dtype, right.dtype)
            node.const = left.const and right.const
            node.null_semantics = "propagate"
            return
        if node.op in Parser.COMPARISONS:
            left_category = "numeric" if left.dtype in NUMERIC_TYPES else left.dtype
            right_category = "numeric" if right.dtype in NUMERIC_TYPES else right.dtype
            if left_category != right_category or left_category not in {"numeric", "bool"}:
                raise self._error(
                    node,
                    f"cannot compare {left.dtype!r} with {right.dtype!r}",
                )
            node.dtype = "bool"
            node.const = left.const and right.const
            node.null_semantics = "reject_null"
            return
        if node.op in {"and", "or"}:
            if left.dtype != "bool" or right.dtype != "bool":
                raise self._error(node, f"operator {node.op!r} requires boolean operands")
            node.dtype = "bool"
            node.const = left.const and right.const
            node.null_semantics = "propagate"
            return
        raise self._error(node, f"unknown binary operator {node.op!r}")

    def _check_function(self, node: ExprNode) -> None:
        name = node.op
        args = node.children
        if name == "abs":
            _require_arity(node, self.expression_id, 1)
            if args[0].dtype not in NUMERIC_TYPES:
                raise self._error(node, "abs requires a numeric argument")
            node.dtype = args[0].dtype
        elif name == "sqrt":
            _require_arity(node, self.expression_id, 1)
            if args[0].dtype not in NUMERIC_TYPES:
                raise self._error(node, "sqrt requires a numeric argument")
            node.dtype = "float64"
        elif name in {"sin", "cos", "deg2rad", "rad2deg"}:
            _require_arity(node, self.expression_id, 1)
            if args[0].dtype not in NUMERIC_TYPES:
                raise self._error(node, f"{name} requires a numeric argument")
            node.dtype = "float64"
        elif name == "clamp":
            _require_arity(node, self.expression_id, 3)
            if any(arg.dtype not in NUMERIC_TYPES for arg in args):
                raise self._error(node, "clamp requires three numeric arguments")
            node.dtype = _promote_numeric(_promote_numeric(args[0].dtype, args[1].dtype), args[2].dtype)
        elif name in {"min", "max"}:
            if len(args) < 2:
                raise self._error(node, f"{name} requires at least two arguments")
            if any(arg.dtype not in NUMERIC_TYPES for arg in args):
                raise self._error(node, f"{name} requires numeric arguments")
            dtype = args[0].dtype
            for arg in args[1:]:
                dtype = _promote_numeric(dtype, arg.dtype)
            node.dtype = dtype
        else:
            raise self._error(node, f"unknown function {name!r}")
        node.const = all(arg.const for arg in args)
        node.null_semantics = "propagate"


def parse_and_check(text: str, expression_id: str, schema: dict[str, str]) -> tuple[ExprNode, dict[str, str]]:
    root = Parser(text, expression_id).parse()
    referenced = TypeChecker(expression_id, schema).check(root)
    return root, referenced


def _fold_error(node: ExprNode, expression_id: str, message: str) -> FoldError:
    return FoldError(
        message,
        expression_id=expression_id,
        node_id=node.node_id,
        position=node.span[0],
        span=node.span,
    )


def _finite_scalar(value: Any, node: ExprNode, expression_id: str) -> Any:
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        value = float(value)
    if isinstance(value, float) and not math.isfinite(value):
        raise _fold_error(node, expression_id, "constant expression produced a non-finite value")
    if node.dtype == "int64":
        return int(value)
    if node.dtype == "bool":
        return bool(value)
    if node.dtype == "float64":
        return float(value)
    return value


def eval_constant_node(
    node: ExprNode,
    values: list[Any],
    expression_id: str,
) -> Any:
    op = node.op
    try:
        if node.kind == "unary":
            value = values[0]
            if op == "+":
                result = +value
            elif op == "-":
                result = -value
            elif op == "not":
                result = not bool(value)
            else:
                raise _fold_error(node, expression_id, f"unknown unary operator {op!r}")
        elif node.kind == "binary":
            left, right = values
            if op == "+":
                result = left + right
            elif op == "-":
                result = left - right
            elif op == "*":
                result = left * right
            elif op == "/":
                if right == 0:
                    raise _fold_error(node, expression_id, "division by zero during constant folding")
                result = np.float64(left) / np.float64(right)
            elif op == "<":
                result = left < right
            elif op == "<=":
                result = left <= right
            elif op == ">":
                result = left > right
            elif op == ">=":
                result = left >= right
            elif op == "==":
                result = left == right
            elif op == "!=":
                result = left != right
            elif op == "and":
                result = bool(left) and bool(right)
            elif op == "or":
                result = bool(left) or bool(right)
            else:
                raise _fold_error(node, expression_id, f"unknown binary operator {op!r}")
        elif node.kind == "function":
            if op == "abs":
                result = abs(values[0])
            elif op == "sqrt":
                if values[0] < 0:
                    raise _fold_error(node, expression_id, "sqrt received a negative argument")
                result = np.sqrt(np.float64(values[0]))
            elif op == "sin":
                result = np.sin(np.float64(values[0]))
            elif op == "cos":
                result = np.cos(np.float64(values[0]))
            elif op == "deg2rad":
                result = np.deg2rad(np.float64(values[0]))
            elif op == "rad2deg":
                result = np.rad2deg(np.float64(values[0]))
            elif op == "clamp":
                value, low, high = values
                if low > high:
                    raise _fold_error(node, expression_id, "clamp lower bound exceeds upper bound")
                result = np.clip(np.float64(value), np.float64(low), np.float64(high))
            elif op == "min":
                result = values[0]
                for value in values[1:]:
                    result = min(result, value)
            elif op == "max":
                result = values[0]
                for value in values[1:]:
                    result = max(result, value)
            else:
                raise _fold_error(node, expression_id, f"unknown function {op!r}")
        else:
            raise _fold_error(node, expression_id, f"node {node.kind!r} is not constant")
    except FoldError:
        raise
    except (OverflowError, ValueError, ZeroDivisionError) as exc:
        raise _fold_error(node, expression_id, f"invalid constant expression: {exc}") from exc
    return _finite_scalar(result, node, expression_id)


def serialize_node(node: ExprNode) -> dict[str, Any]:
    result: dict[str, Any] = {
        "node_id": node.node_id,
        "kind": node.kind,
        "dtype": node.dtype,
        "const": node.const,
        "null_semantics": node.null_semantics,
        "span": [node.span[0], node.span[1]],
    }
    if node.op is not None:
        result["op"] = node.op
    if node.kind == "literal":
        result["value"] = node.value
    if node.kind == "variable":
        result["variable"] = node.variable
        result["variable_type"] = node.variable_type
    if node.folded_from_count is not None:
        result["folded_from_nodes"] = node.folded_from_count
    if node.children:
        result["children"] = [serialize_node(child) for child in node.children]
    return result


def _clone_with_children(node: ExprNode, children: list[ExprNode]) -> ExprNode:
    return ExprNode(
        kind=node.kind,
        span=node.span,
        node_id=node.node_id,
        op=node.op,
        value=node.value,
        variable=node.variable,
        variable_type=node.variable_type,
        dtype=node.dtype,
        const=node.const,
        null_semantics=node.null_semantics,
        children=children,
        folded_from_count=node.folded_from_count,
    )


def _variable_descriptors(root: ExprNode) -> list[dict[str, Any]]:
    variables: list[dict[str, Any]] = []
    for node in walk_preorder(root):
        if node.kind == "variable":
            variables.append(
                {
                    "node_id": node.node_id,
                    "variable": node.variable,
                    "variable_type": node.variable_type,
                    "span": [node.span[0], node.span[1]],
                }
            )
    return variables


def _descendant_ids(node: ExprNode) -> set[int]:
    return {child.node_id for child in walk_preorder(node)}


def _fold_node(
    node: ExprNode,
    expression_id: str,
    variables_not_folded: list[dict[str, Any]],
) -> tuple[ExprNode, list[dict[str, Any]]]:
    if node.kind in {"literal", "variable"}:
        return _clone_with_children(node, []), []
    folded_children: list[ExprNode] = []
    nested_records: list[dict[str, Any]] = []
    for child in node.children:
        folded_child, child_records = _fold_node(child, expression_id, variables_not_folded)
        folded_children.append(folded_child)
        nested_records.extend(child_records)
    rebuilt = _clone_with_children(node, folded_children)
    if all(child.const for child in folded_children):
        values = [child.value for child in folded_children]
        folded_value = eval_constant_node(rebuilt, values, expression_id)
        replaced_count = count_nodes(node)
        replacement = ExprNode(
            kind="literal",
            span=node.span,
            node_id=node.node_id,
            value=folded_value,
            dtype=node.dtype,
            const=True,
            null_semantics="none",
            folded_from_count=replaced_count,
        )
        record = {
            "node_id": node.node_id,
            "span": [node.span[0], node.span[1]],
            "replaced_node_count": replaced_count,
            "folded_value": folded_value,
            "folded_dtype": node.dtype,
            "variables_not_folded": [
                dict(variable) for variable in variables_not_folded
            ],
            "_folded_node_ids": sorted(_descendant_ids(node)),
        }
        return replacement, [record]
    return rebuilt, nested_records


def fold_expression(
    original_root: ExprNode,
    expression_id: str,
) -> FoldResult:
    original_count = count_nodes(original_root)
    unfolded_variables = _variable_descriptors(original_root)
    folded_root, records = _fold_node(original_root, expression_id, unfolded_variables)
    folded_count = count_nodes(folded_root)
    folded_node_ids: set[int] = set()
    public_records: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        ids = set(record.pop("_folded_node_ids"))
        folded_node_ids.update(ids)
        public_record = {
            "record_index": index,
            **record,
        }
        public_records.append(public_record)
    if folded_count >= original_count:
        public_records = []
        folded_node_ids = set()
    node_records: list[dict[str, Any]] = []
    folded_group: dict[int, int] = {}
    for record in public_records:
        for node_id in range(record["node_id"], record["node_id"] + record["replaced_node_count"]):
            folded_group[node_id] = record["node_id"]
    for node in walk_preorder(original_root):
        is_folded = node.node_id in folded_node_ids
        record: dict[str, Any] = {
            "node_id": node.node_id,
            "kind": node.kind,
            "dtype": node.dtype,
            "const": node.const,
            "null_semantics": node.null_semantics,
            "span": [node.span[0], node.span[1]],
            "folded": is_folded,
            "folded_by": folded_group.get(node.node_id),
        }
        if node.op is not None:
            record["op"] = node.op
        if node.kind == "variable":
            record["variable"] = node.variable
            record["variable_type"] = node.variable_type
        if node.kind == "literal":
            record["value"] = node.value
        node_records.append(record)
    saved = original_count - folded_count
    if saved > 0:
        benefit_status = "beneficial"
        benefit_reason = "constant_subtrees_folded"
    else:
        benefit_status = "no_benefit"
        has_literal = any(node.kind == "literal" for node in walk_preorder(original_root))
        benefit_reason = "only_leaf_constants" if has_literal else "no_constant_subtree"
    return FoldResult(
        original_root=original_root,
        folded_root=folded_root,
        original_node_count=original_count,
        folded_node_count=folded_count,
        fold_records=public_records,
        node_records=node_records,
        unfolded_variables=unfolded_variables,
        benefit_status=benefit_status,
        benefit_reason=benefit_reason,
        saved_evals_per_batch=saved,
    )


def compile_expression(spec: ExpressionSpec, schema: dict[str, str]) -> CompiledExpression:
    root, referenced = parse_and_check(spec.text, spec.expression_id, schema)
    fold_result = fold_expression(root, spec.expression_id)
    return CompiledExpression(
        spec=spec,
        schema={name: normalize_dtype(dtype) for name, dtype in schema.items()},
        original_root=root,
        fold_result=fold_result,
        referenced_variables=referenced,
    )
