"""Filter expression tree parsing.

Two input forms are supported and produce the same normalized tree:

* JSON (the primary form), e.g.
  ``{"op": "and", "nodes": [{"col": "site_id", "op": "==", "value": 100}]}``
* a compact string with ``and`` / ``or`` / ``not`` and parenthesized groups.

Leaf predicates are column comparisons against a literal.  Null handling is
not expressed in the tree itself; the evaluator applies three-valued logic
from the unified null bitmaps.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .schema import UNIFIED_COLUMNS

COMPARISONS = {"eq", "ne", "lt", "le", "gt", "ge"}
COMP_ALIASES = {
    "==": "eq",
    "!=": "ne",
    "<": "lt",
    "<=": "le",
    ">": "gt",
    ">=": "ge",
    "=": "eq",
    "<>": "ne",
    "eq": "eq",
    "ne": "ne",
    "lt": "lt",
    "le": "le",
    "gt": "gt",
    "ge": "ge",
}
LOGICAL_OPS = {"and", "or", "not"}


@dataclass(frozen=True)
class Node:
    op: str
    col: str | None = None
    value: Any = None
    nodes: tuple["Node", ...] = field(default_factory=tuple)

    def is_leaf(self) -> bool:
        return self.op in COMPARISONS

    def to_dict(self) -> dict[str, Any]:
        if self.is_leaf():
            return {"col": self.col, "op": self.op, "value": self.value}
        data: dict[str, Any] = {"op": self.op}
        if self.op == "not":
            data["node"] = self.nodes[0].to_dict()
        else:
            data["nodes"] = [child.to_dict() for child in self.nodes]
        return data


def _from_dict(data: dict[str, Any]) -> Node:
    op = str(data["op"]).lower()
    if op in COMP_ALIASES:
        op = COMP_ALIASES[op]
    if op in COMPARISONS:
        col = data.get("col") or data.get("column")
        if col not in UNIFIED_COLUMNS:
            raise ValueError(f"unknown filter column: {col!r}")
        if "value" not in data:
            raise ValueError(f"predicate on {col} lacks a literal value")
        return Node(op=op, col=col, value=data["value"])
    if op == "and" or op == "or":
        raw_children = data.get("nodes") or data.get("children") or []
        if not raw_children:
            raise ValueError(f"{op} node requires at least one child")
        children: list[Node] = []
        for child in raw_children:
            parsed = _from_dict(child)
            if parsed.op == op:
                children.extend(parsed.nodes)
            else:
                children.append(parsed)
        return Node(op=op, nodes=children)
    if op == "not":
        child = data.get("node") or data.get("child")
        if child is None:
            raise ValueError("not node requires a child")
        return Node(op="not", nodes=(_from_dict(child),))
    raise ValueError(f"unsupported expression operator: {op!r}")


def parse_json(text: str) -> Node:
    return _from_dict(json.loads(text))


class _StringParser:
    """Tiny recursive-descent parser for compact filter strings."""

    def __init__(self, text: str) -> None:
        self.tokens = self._tokenize(text)
        self.pos = 0

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        tokens: list[str] = []
        i = 0
        while i < len(text):
            char = text[i]
            if char.isspace():
                i += 1
            elif char in "()":
                tokens.append(char)
                i += 1
            elif text[i : i + 2] in ("==", "!=", "<=", ">="):
                tokens.append(text[i : i + 2])
                i += 2
            elif char in "<>=":
                tokens.append(char)
                i += 1
            else:
                start = i
                while i < len(text) and (
                    text[i].isalnum() or text[i] in "._-"
                ):
                    i += 1
                if i == start:
                    raise ValueError(f"unexpected character {char!r}")
                tokens.append(text[start:i])
        return tokens

    def _peek(self) -> str | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _take(self) -> str:
        token = self.tokens[self.pos]
        self.pos += 1
        return token

    def parse(self) -> Node:
        node = self._parse_or()
        if self._peek() is not None:
            raise ValueError(f"unexpected trailing token {self._peek()!r}")
        return node

    def _parse_or(self) -> Node:
        node = self._parse_and()
        while self._peek() and self._peek().lower() == "or":
            self._take()
            right = self._parse_and()
            node = Node(op="or", nodes=(node, right))
        return node

    def _parse_and(self) -> Node:
        node = self._parse_unary()
        while self._peek() and self._peek().lower() == "and":
            self._take()
            right = self._parse_unary()
            node = Node(op="and", nodes=(node, right))
        return node

    def _parse_unary(self) -> Node:
        token = self._peek()
        if token and token.lower() == "not":
            self._take()
            return Node(op="not", nodes=(self._parse_unary(),))
        return self._parse_primary()

    def _parse_primary(self) -> Node:
        token = self._peek()
        if token == "(":
            self._take()
            node = self._parse_or()
            if self._take() != ")":
                raise ValueError("missing closing parenthesis")
            return node
        col = self._take()
        if col is None or col in ("and", "or", "not"):
            raise ValueError(f"expected column name, got {col!r}")
        if col not in UNIFIED_COLUMNS:
            raise ValueError(f"unknown filter column: {col!r}")
        op_token = self._take()
        op = COMP_ALIASES.get(op_token)
        if op is None:
            raise ValueError(f"expected comparison operator, got {op_token!r}")
        value = self._parse_literal(self._take())
        return Node(op=op, col=col, value=value)

    @staticmethod
    def _parse_literal(token: str) -> Any:
        lowered = token.lower()
        if lowered in ("true", "false"):
            return lowered == "true"
        try:
            return int(token)
        except ValueError:
            pass
        try:
            return float(token)
        except ValueError:
            pass
        return token


def parse_string(text: str) -> Node:
    return _flatten_chains(_StringParser(text).parse())


def _flatten_chains(node: Node) -> Node:
    if node.is_leaf():
        return node
    if node.op == "not":
        return Node(op="not", nodes=(_flatten_chains(node.nodes[0]),))
    children: list[Node] = []
    for child in node.nodes:
        flattened = _flatten_chains(child)
        if flattened.op == node.op:
            children.extend(flattened.nodes)
        else:
            children.append(flattened)
    return Node(op=node.op, nodes=tuple(children))


def parse_expression(text: str) -> Node:
    """Auto-detect JSON versus compact string expressions."""
    stripped = text.strip()
    if stripped.startswith("{"):
        return parse_json(stripped)
    return parse_string(stripped)


def iter_leaves(node: Node) -> list[Node]:
    if node.is_leaf():
        return [node]
    leaves: list[Node] = []
    for child in node.nodes:
        leaves.extend(iter_leaves(child))
    return leaves


def top_level_conjuncts(node: Node) -> list[Node]:
    """Flatten a top-level AND chain for cascade ordering.

    A non-AND root is treated as a single conjunct; nested AND/OR/NOT nodes
    stay intact and are evaluated as a whole at their cascade position.
    """
    if node.op == "and":
        conjuncts: list[Node] = []
        for child in node.nodes:
            conjuncts.extend(top_level_conjuncts(child))
        return conjuncts
    return [node]
