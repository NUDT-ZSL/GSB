"""Logical-plan normalization: alias elimination, folding and predicate ordering."""

from __future__ import annotations

from dataclasses import dataclass, field

from .expr import (
    Expr,
    expr_signature,
    flatten_and,
    fold_expr,
    make_and,
    render_expr,
)
from .plan import PlanNode, render_plan


@dataclass
class NormalizationResult:
    plan: PlanNode
    before_plan: str
    after_plan: str
    differences: list = field(default_factory=list)


class Normalizer:
    def __init__(self, plan):
        self.original = plan.clone()
        self.diffs = []

    def run(self):
        normalized = self._normalize_node(self.original.clone(), "0")
        return NormalizationResult(
            plan=normalized,
            before_plan=render_plan(self.original),
            after_plan=render_plan(normalized),
            differences=self.diffs,
        )

    def _record(self, kind, path, before, after):
        if before == after:
            return
        self.diffs.append(
            {
                "kind": kind,
                "path": path,
                "before": before,
                "after": after,
            }
        )

    def _normalize_node(self, node, path):
        if node.kind == "scan":
            alias = node.props.get("alias")
            table = node.props.get("table")
            if alias and table and alias != table:
                self._record("table_alias_removed", path, alias, table)
                node.props["alias"] = table
        node.props["join_type"] = str(node.props.get("join_type", "inner")).lower()

        for key in ("predicate", "condition", "on"):
            if key in node.props and node.props[key] is not None:
                before = render_expr(node.props[key])
                node.props[key] = self._normalize_expr(node.props[key], path, key)
                node.props[key] = self._normalize_predicate(node.props[key], path)
                after = render_expr(node.props[key])
                if before != after:
                    self._record("predicate_normalized", path, before, after)

        for item in node.props.get("items", []) or []:
            item["expr"] = self._normalize_expr(item["expr"], path, "project_expr")
        node.props["group_by"] = [
            self._normalize_expr(expr, path, "group_by") for expr in (node.props.get("group_by") or [])
        ]
        for spec in node.props.get("aggregates", []) or []:
            if spec.get("arg") is not None:
                spec["arg"] = self._normalize_expr(spec["arg"], path, "aggregate_arg")
        for item in node.props.get("order_by", []) or []:
            item["expr"] = self._normalize_expr(item["expr"], path, "order_by")
        for expr in list(node.props.get("correlation_predicates", []) or []):
            # correlation_predicates is informational; normalization keeps it stable.
            expr.args = [self._normalize_expr(arg, path, "correlation") for arg in expr.args]

        for index, child in enumerate(node.children):
            node.children[index] = self._normalize_node(child, "%s.%d" % (path, index))
        return node

    def _normalize_expr(self, expr: Expr, path, context):
        original = expr_signature(expr)
        if expr.kind == "col":
            qualifier = expr.qualifier
            binding = expr.binding
            if qualifier and binding and qualifier != binding:
                expr.qualifier = binding
                self._record(
                    "column_qualifier_normalized",
                    path,
                    "%s.%s" % (qualifier, expr.value),
                    "%s.%s" % (binding, expr.value),
                )
        if expr.kind == "func":
            expr.value = str(expr.value).lower()
        expr.args = [self._normalize_expr(arg, path, context) for arg in expr.args]
        folded = fold_expr(expr)
        if expr_signature(folded) != original:
            self._record("constant_folded", path, render_expr(expr), render_expr(folded))
        return folded

    def _normalize_predicate(self, expr: Expr, path):
        original = expr_signature(expr)
        conjuncts = flatten_and(expr)
        filtered = []
        for term in conjuncts:
            if term.kind == "lit" and term.value is True:
                continue
            filtered.append(term)
        filtered.sort(key=expr_signature)
        normalized = make_and(filtered)
        if normalized is None:
            from .expr import lit

            normalized = lit(True)
        if expr_signature(normalized) != original:
            self._record("conjuncts_sorted", path, render_expr(expr), render_expr(normalized))
        return normalized


def normalize_plan(plan):
    return Normalizer(plan).run()

