"""Logical plan IR, traversal, signatures and text rendering."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .expr import canonical_expr, expr_to_dict


@dataclass
class PlanNode:
    kind: str
    props: Dict[str, Any] = field(default_factory=dict)
    children: List["PlanNode"] = field(default_factory=list)

    def clone(self):
        return copy.deepcopy(self)

    def add_child(self, child):
        self.children.append(child)
        return self

    def to_dict(self):
        return {
            "kind": self.kind,
            "props": encode_props(self.props),
            "children": [c.to_dict() for c in self.children],
        }


def encode_props(props):
    result = {}
    for key, value in props.items():
        result[key] = encode_value(value)
    return result


def encode_value(value):
    from .expr import Expr

    if isinstance(value, Expr):
        return expr_to_dict(value)
    if isinstance(value, dict):
        return {k: encode_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode_value(v) for v in value]
    return value


def _canonical_props(props):
    from .expr import Expr

    result = {}
    for key, value in props.items():
        if key in ("original_sql", "display_name"):
            continue
        result[key] = _canonical_value(value)
    return result


def _canonical_value(value):
    from .expr import Expr

    if isinstance(value, Expr):
        return canonical_expr(value)
    if isinstance(value, dict):
        return {str(k): _canonical_value(v) for k, v in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonical_value(v) for v in value]
    if isinstance(value, float):
        return format(value, ".17g")
    return value


def canonical_plan(node: PlanNode):
    return {
        "kind": node.kind,
        "props": _canonical_props(node.props),
        "children": [canonical_plan(c) for c in node.children],
    }


def plan_signature(node: PlanNode):
    payload = json.dumps(
        canonical_plan(node),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def plan_signature_full(node: PlanNode):
    return json.dumps(
        canonical_plan(node),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def postorder(node: PlanNode, path="0"):
    for index, child in enumerate(node.children):
        child_path = "%s.%d" % (path, index)
        yield from postorder(child, child_path)
    yield path, node


def preorder(node: PlanNode, path="0"):
    yield path, node
    for index, child in enumerate(node.children):
        yield from preorder(child, "%s.%d" % (path, index))


def find_node(root: PlanNode, target_path: str):
    for path, node in preorder(root):
        if path == target_path:
            return node
    return None


def replace_at_path(root: PlanNode, target_path: str, replacement: Optional[PlanNode]):
    if target_path == "0":
        return replacement
    parts = [int(p) for p in target_path.split(".")[1:]]
    node = root
    for part in parts[:-1]:
        node = node.children[part]
    last = parts[-1]
    if replacement is None:
        del node.children[last]
    else:
        node.children[last] = replacement
    return root


def plan_columns(node: PlanNode):
    """Return output column keys/names for a logical subtree."""
    if node.kind == "scan":
        table = node.props.get("table", "")
        return ["%s.%s" % (table, c) for c in node.props.get("columns", [])]
    if node.kind == "project":
        return [item["alias"] for item in node.props.get("items", [])]
    if node.kind == "aggregate":
        result = list(node.props.get("group_keys", []))
        for spec in node.props.get("aggregates", []):
            result.append(spec["key"])
        return result
    if node.kind == "filter":
        return plan_columns(node.children[0]) if node.children else []
    if node.kind == "subquery":
        if node.children:
            child_cols = plan_columns(node.children[0])
            outputs = node.props.get("columns")
            base = list(outputs) if outputs else child_cols
            if node.props.get("mode") == "derived" and node.props.get("alias"):
                return ["%s.%s" % (node.props["alias"], column) for column in base]
            return base
        return list(node.props.get("columns", []))
    if node.kind == "join":
        if node.props.get("join_type") == "semi":
            return plan_columns(node.children[0]) if node.children else []
        if node.props.get("join_type") == "anti":
            return plan_columns(node.children[0]) if node.children else []
        result = []
        for child in node.children:
            result.extend(plan_columns(child))
        return result
    if node.children:
        return plan_columns(node.children[0])
    return []


def all_column_refs(node: PlanNode):
    from .expr import expr_columns

    refs = []
    seen = set()

    def visit_expr(expr):
        for key in expr_columns(expr):
            if key not in seen:
                seen.add(key)
                refs.append(key)

    def visit(n):
        for key in ("predicate", "condition", "on"):
            visit_expr(n.props.get(key))
        for item in n.props.get("items", []) or []:
            visit_expr(item.get("expr"))
        for expr in n.props.get("group_by", []) or []:
            visit_expr(expr)
        for spec in n.props.get("aggregates", []) or []:
            visit_expr(spec.get("arg"))
        for item in n.props.get("order_by", []) or []:
            visit_expr(item.get("expr"))
        for expr in n.props.get("correlation_predicates", []) or []:
            visit_expr(expr)
        for child in n.children:
            visit(child)

    visit(node)
    return refs


def referenced_columns_outside(node: PlanNode, scan_path: str, root: PlanNode):
    """Columns referenced anywhere outside a scan subtree and in the scan's local ancestors."""
    from .expr import expr_columns

    refs = []
    seen = set()

    def add_from_expr(expr):
        for key in expr_columns(expr):
            if key not in seen:
                seen.add(key)
                refs.append(key)

    def visit(n, path, inside_scan):
        is_scan = (path == scan_path)
        for key in ("predicate", "condition", "on"):
            expr = n.props.get(key)
            if expr is not None and not (inside_scan and is_scan):
                add_from_expr(expr)
        for item in n.props.get("items", []) or []:
            add_from_expr(item.get("expr"))
        for expr in n.props.get("group_by", []) or []:
            add_from_expr(expr)
        for spec in n.props.get("aggregates", []) or []:
            add_from_expr(spec.get("arg"))
        for item in n.props.get("order_by", []) or []:
            add_from_expr(item.get("expr"))
        for index, child in enumerate(n.children):
            visit(child, path + "." + str(index), inside_scan or is_scan)

    visit(root, "0", False)
    return refs


def render_plan(node: PlanNode):
    lines = []

    def visit(n, prefix="", last=True):
        connector = "`- " if last else "|- "
        lines.append(prefix + connector + _node_label(n))
        child_prefix = prefix + ("   " if last else "|  ")
        for index, child in enumerate(n.children):
            visit(child, child_prefix, index == len(n.children) - 1)

    lines.append(_node_label(node))
    for index, child in enumerate(node.children):
        visit(child, "", index == len(node.children) - 1)
    return "\n".join(lines)


def _node_label(node):
    from .expr import render_expr

    kind = node.kind
    props = node.props
    if kind == "scan":
        return "Scan(table=%s, alias=%s, columns=[%s])" % (
            props.get("table"),
            props.get("alias"),
            ",".join(props.get("columns", [])),
        )
    if kind == "filter":
        return "Filter(%s)" % render_expr(props.get("predicate"))
    if kind == "join":
        return "Join(type=%s, condition=%s)" % (
            props.get("join_type", "inner"),
            render_expr(props.get("condition")),
        )
    if kind == "aggregate":
        groups = ", ".join(render_expr(e) for e in props.get("group_by", []))
        aggs = ", ".join(
            "%s(%s%s)->%s"
            % (
                spec["func"].upper(),
                "DISTINCT " if spec.get("distinct") else "",
                render_expr(spec.get("arg")),
                spec["key"],
            )
            for spec in props.get("aggregates", [])
        )
        return "Aggregate(group=[%s], aggs=[%s])" % (groups, aggs)
    if kind == "project":
        items = ", ".join("%s=%s" % (i["alias"], render_expr(i["expr"])) for i in props.get("items", []))
        extras = []
        if props.get("distinct"):
            extras.append("distinct")
        if props.get("limit") is not None:
            extras.append("limit=%s" % props["limit"])
        suffix = ("; " + ",".join(extras)) if extras else ""
        return "Project([%s]%s)" % (items, suffix)
    if kind == "subquery":
        return "Subquery(id=%s, alias=%s, mode=%s, correlated=%s)" % (
            props.get("subquery_id"),
            props.get("alias"),
            props.get("mode"),
            props.get("correlated"),
        )
    return "%s(%s)" % (kind.title(), json.dumps(encode_props(props), sort_keys=True, ensure_ascii=False))


def count_nodes(node):
    return 1 + sum(count_nodes(c) for c in node.children)

