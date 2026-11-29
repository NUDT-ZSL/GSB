"""Equivalence-preserving rewrite rules and their algebraic checks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .expr import (
    Expr,
    col_key,
    expr_columns,
    expr_has_kind,
    expr_signature,
    flatten_and,
    make_and,
    render_expr,
)
from .plan import (
    PlanNode,
    all_column_refs,
    find_node,
    plan_columns,
    plan_signature,
    replace_at_path,
    render_plan,
)


@dataclass
class Check:
    name: str
    passed: bool
    detail: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Proposal:
    rule_name: str
    priority: int
    path: str
    root: PlanNode
    before_subtree: str
    after_subtree: str
    details: Dict[str, Any]
    checks: List[Check]

    @property
    def passed(self):
        return all(check.passed for check in self.checks)

    @property
    def violations(self):
        return [
            {"condition": check.name, "detail": check.detail}
            for check in self.checks
            if not check.passed
        ]


class Rule:
    name = "base"
    priority = 100

    def propose(self, root: PlanNode, path: str, node: PlanNode) -> Optional[Proposal]:
        raise NotImplementedError

    def _proposal(self, rule_name, priority, path, before_node, root, details, checks):
        after_node = find_node(root, path)
        return Proposal(
            rule_name=rule_name,
            priority=priority,
            path=path,
            root=root,
            before_subtree=render_plan(before_node),
            after_subtree=render_plan(after_node) if after_node is not None else "<removed>",
            details=details,
            checks=checks,
        )


def _side_columns(node):
    return set(plan_columns(node))


def _term_side(term, left_cols, right_cols):
    refs = set(expr_columns(term))
    in_left = refs.issubset(left_cols)
    in_right = refs.issubset(right_cols)
    if in_left and in_right:
        return "left" if refs else "left"
    if in_left:
        return "left"
    if in_right:
        return "right"
    return "both"


def _wrap_filter(child, terms):
    return PlanNode("filter", {"predicate": make_and(terms)}, [child])


class PredicatePushdownRule(Rule):
    name = "predicate_pushdown"
    priority = 10

    def propose(self, root, path, node):
        if node.kind != "filter" or not node.children:
            return None
        if len(node.children) > 1:
            # EXISTS/IN subqueries are tied to the filter predicate.  Do not
            # split the predicate while an unprocessed subquery child remains.
            return None
        input_node = node.children[0]
        terms = flatten_and(node.props.get("predicate"))
        if not terms:
            return None
        if any(expr_has_kind(term, {"exists", "in_subquery", "raw_subquery"}) for term in terms):
            return None

        if input_node.kind == "filter":
            return self._merge_filter(root, path, node, terms)
        if input_node.kind != "join":
            return None

        join_type = str(input_node.props.get("join_type", "inner")).lower()
        left = input_node.children[0]
        right = input_node.children[1]
        left_cols = _side_columns(left)
        right_cols = _side_columns(right)
        left_terms, right_terms, stay = [], [], []
        checks = []
        moved = []
        unsafe_crossing = False

        for term in terms:
            side = _term_side(term, left_cols, right_cols)
            if join_type in ("inner", "cross"):
                if side == "left":
                    left_terms.append(term)
                elif side == "right":
                    right_terms.append(term)
                else:
                    stay.append(term)
            elif join_type in ("left", "semi"):
                if side == "left":
                    left_terms.append(term)
                elif side == "right" and join_type == "left":
                    # Proposed only so the verifier can record the outer-join
                    # violation and roll the rewrite back.
                    right_terms.append(term)
                    unsafe_crossing = True
                else:
                    stay.append(term)
            elif join_type == "right":
                if side == "right":
                    right_terms.append(term)
                elif side == "left":
                    left_terms.append(term)
                    unsafe_crossing = True
                else:
                    stay.append(term)
            elif join_type == "anti":
                if side == "left":
                    left_terms.append(term)
                else:
                    stay.append(term)
            else:
                if side == "left":
                    left_terms.append(term)
                    unsafe_crossing = True
                elif side == "right":
                    right_terms.append(term)
                    unsafe_crossing = True
                else:
                    stay.append(term)

        if not left_terms and not right_terms:
            return None

        candidate = root.clone()
        target = find_node(candidate, path)
        target_join = target.children[0]
        if left_terms:
            target_join.children[0] = _wrap_filter(target_join.children[0], left_terms)
            moved.append(
                {
                    "side": "left",
                    "predicates": [render_expr(t) for t in left_terms],
                    "available_columns": sorted(left_cols),
                }
            )
        if right_terms:
            target_join.children[1] = _wrap_filter(target_join.children[1], right_terms)
            moved.append(
                {
                    "side": "right",
                    "predicates": [render_expr(t) for t in right_terms],
                    "available_columns": sorted(right_cols),
                }
            )
        if stay:
            target.props["predicate"] = make_and(stay)
        else:
            candidate = replace_at_path(candidate, path, target_join)

        for item in moved:
            available = set(item["available_columns"])
            predicates = left_terms if item["side"] == "left" else right_terms
            refs = set()
            for term in predicates:
                refs.update(expr_columns(term))
            checks.append(
                Check(
                    "dependent_columns_available_at_target",
                    refs.issubset(available),
                    {
                        "side": item["side"],
                        "dependent_columns": sorted(refs),
                        "available_columns": sorted(available),
                    },
                )
            )
        checks.append(
            Check(
                "outer_join_side_not_crossed",
                not unsafe_crossing,
                {
                    "join_type": join_type,
                    "violation": (
                        "predicate was pushed into the null-supplying or non-preserved side"
                        if unsafe_crossing
                        else None
                    ),
                },
            )
        )
        details = {
            "join_type": join_type,
            "pushed": moved,
            "kept_above_join": [render_expr(t) for t in stay],
        }
        return self._proposal(self.name, self.priority, path, node, candidate, details, checks)

    def _merge_filter(self, root, path, node, terms):
        child = node.children[0]
        if child.kind != "filter" or len(child.children) > 1:
            return None
        child_terms = flatten_and(child.props.get("predicate"))
        merged = terms + child_terms
        if len(merged) == len(terms):
            return None
        candidate = root.clone()
        target = find_node(candidate, path)
        target_child = target.children[0]
        target.props["predicate"] = make_and(merged)
        target.children = list(target_child.children)
        checks = [
            Check(
                "merged_filters_share_input_schema",
                set(expr_columns(make_and(terms))).issubset(set(plan_columns(target.children[0]))),
                {"input_columns": sorted(plan_columns(target.children[0]))},
            )
        ]
        details = {"merged_predicate_count": len(merged)}
        return self._proposal(self.name, self.priority, path, node, candidate, details, checks)


class ProjectionPruningRule(Rule):
    name = "projection_pruning"
    priority = 20

    def propose(self, root, path, node):
        if node.kind != "scan":
            return None
        table = node.props.get("table")
        columns = list(node.props.get("columns") or [])
        if not columns:
            return None
        refs = set(all_column_refs(root))
        required = [column for column in columns if "%s.%s" % (table, column) in refs]
        if len(required) == len(columns):
            return None
        candidate = root.clone()
        target = find_node(candidate, path)
        target.props["columns"] = required
        checks = [
            Check(
                "retained_columns_cover_upward_references",
                set("%s.%s" % (table, c) for c in required).issuperset(
                    {ref for ref in refs if ref.startswith(table + ".")}
                ),
                {
                    "table": table,
                    "required": sorted(ref for ref in refs if ref.startswith(table + ".")),
                    "retained": required,
                },
            ),
            Check(
                "pruned_columns_not_referenced",
                not any("%s.%s" % (table, c) in refs for c in columns if c not in required),
                {"pruned": [c for c in columns if c not in required]},
            ),
        ]
        details = {
            "table": table,
            "before_columns": columns,
            "after_columns": required,
            "referenced_columns": sorted(ref for ref in refs if ref.startswith(table + ".")),
        }
        return self._proposal(self.name, self.priority, path, node, candidate, details, checks)


class JoinReorderRule(Rule):
    name = "join_reorder"
    priority = 30

    def propose(self, root, path, node):
        if node.kind != "join" or len(node.children) != 2:
            return None
        join_type = str(node.props.get("join_type", "inner")).lower()
        if join_type not in ("inner", "cross"):
            return None
        left, right = node.children
        if plan_signature(left) <= plan_signature(right):
            return None
        candidate = root.clone()
        target = find_node(candidate, path)
        target.children = [target.children[1], target.children[0]]
        left_cols = set(plan_columns(target.children[0]))
        right_cols = set(plan_columns(target.children[1]))
        condition = target.props.get("condition")
        condition_refs = set(expr_columns(condition))
        checks = [
            Check(
                "attribute_mapping_resolves_after_swap",
                condition_refs.issubset(left_cols | right_cols),
                {
                    "condition_columns": sorted(condition_refs),
                    "left_columns": sorted(left_cols),
                    "right_columns": sorted(right_cols),
                },
            ),
            Check(
                "join_output_attributes_unique",
                len(left_cols | right_cols) == len(left_cols) + len(right_cols),
                {
                    "duplicate_columns": sorted(
                        (left_cols & right_cols)
                    )
                },
            ),
        ]
        details = {
            "join_type": join_type,
            "old_left_signature": plan_signature(left),
            "old_right_signature": plan_signature(right),
            "new_left_signature": plan_signature(target.children[0]),
            "new_right_signature": plan_signature(target.children[1]),
        }
        return self._proposal(self.name, self.priority, path, node, candidate, details, checks)


class SubqueryDecorrelationRule(Rule):
    name = "subquery_decorrelation"
    priority = 40

    def propose(self, root, path, node):
        if node.kind != "filter" or len(node.children) < 2:
            return None
        terms = flatten_and(node.props.get("predicate"))
        exists_term = None
        for term in terms:
            if term.kind == "exists" and not (term.options or {}).get("negated"):
                exists_term = term
                break
        if exists_term is None:
            return None
        subquery_id = exists_term.value
        subquery = None
        for child in node.children[1:]:
            if child.kind == "subquery" and child.props.get("subquery_id") == subquery_id:
                subquery = child
                break
        if subquery is None or subquery.props.get("mode") != "exists":
            return None
        if not subquery.children:
            return None

        right_plan = subquery.children[0].clone()
        while right_plan.kind == "project":
            if right_plan.props.get("limit") is not None or right_plan.props.get("offset", 0):
                return None
            right_plan = right_plan.children[0]
        if right_plan.kind == "aggregate":
            return None
        if right_plan.kind != "filter" or len(right_plan.children) != 1:
            return None
        inner_terms = flatten_and(right_plan.props.get("predicate"))
        inner_cols = set(plan_columns(right_plan.children[0]))
        extracted = []
        inner_stay = []
        outer_refs = set()
        inner_refs = set()
        bindings = []
        for term in inner_terms:
            refs = set(expr_columns(term))
            term_outer = refs - inner_cols
            if term_outer:
                extracted.append(term)
                outer_refs.update(term_outer)
                inner_refs.update(refs & inner_cols)
                binding = self._equality_binding(term, inner_cols)
                if binding:
                    bindings.append(binding)
            else:
                inner_stay.append(term)
        if not extracted:
            return None

        if inner_stay:
            new_right = PlanNode(
                "filter",
                {"predicate": make_and(inner_stay)},
                [right_plan.children[0]],
            )
        else:
            new_right = right_plan.children[0]

        candidate = root.clone()
        target = find_node(candidate, path)
        remaining_terms = []
        for term in terms:
            if term is not exists_term and expr_signature(term) != expr_signature(exists_term):
                remaining_terms.append(term)
        other_children = [
            child for child in target.children[1:] if child.props.get("subquery_id") != subquery_id
        ]
        semi = PlanNode(
            "join",
            {"join_type": "semi", "condition": make_and(extracted)},
            [target.children[0], new_right],
        )
        if remaining_terms:
            target.props["predicate"] = make_and(remaining_terms)
            target.children = [semi] + other_children
        elif other_children:
            target.props["predicate"] = Expr("lit", value=True)
            target.children = [semi] + other_children
        else:
            candidate = replace_at_path(candidate, path, semi)

        left_cols = set(plan_columns(target.children[0] if target.children else semi.children[0]))
        inner_available = set(plan_columns(new_right))
        all_refs = set()
        for term in extracted:
            all_refs.update(expr_columns(term))
        checks = [
            Check(
                "outer_correlation_columns_bound",
                outer_refs.issubset(left_cols),
                {
                    "outer_columns": sorted(outer_refs),
                    "left_columns": sorted(left_cols),
                },
            ),
            Check(
                "inner_correlation_columns_resolvable",
                inner_refs.issubset(inner_available),
                {
                    "inner_columns": sorted(inner_refs),
                    "right_columns": sorted(inner_available),
                },
            ),
            Check(
                "correlation_predicates_extracted",
                bool(extracted) and all_refs.issubset(left_cols | inner_available),
                {
                    "extracted": [render_expr(term) for term in extracted],
                    "bound_columns": sorted(all_refs),
                },
            ),
            Check(
                "subquery_has_no_aggregate",
                not any(n.kind == "aggregate" for n in _walk(new_right)),
                {"operator": "aggregate"},
            ),
        ]
        details = {
            "subquery_id": subquery_id,
            "correlated": bool(subquery.props.get("correlated")),
            "extracted_predicates": [render_expr(term) for term in extracted],
            "remaining_inner_predicates": [render_expr(term) for term in inner_stay],
            "bindings": bindings,
            "replacement": "semi_join",
        }
        return self._proposal(self.name, self.priority, path, node, candidate, details, checks)

    def _equality_binding(self, term, inner_cols):
        if term.kind != "binary" or term.value not in ("=", "==") or len(term.args) != 2:
            return None
        left_refs = set(expr_columns(term.args[0]))
        right_refs = set(expr_columns(term.args[1]))
        if left_refs and left_refs.issubset(inner_cols) and right_refs.isdisjoint(inner_cols):
            return {
                "outer": sorted(right_refs),
                "inner": sorted(left_refs),
                "predicate": render_expr(term),
            }
        if right_refs and right_refs.issubset(inner_cols) and left_refs.isdisjoint(inner_cols):
            return {
                "outer": sorted(left_refs),
                "inner": sorted(right_refs),
                "predicate": render_expr(term),
            }
        return None


def _walk(node):
    yield node
    for child in node.children:
        yield from _walk(child)


def default_rules():
    return [
        PredicatePushdownRule(),
        ProjectionPruningRule(),
        JoinReorderRule(),
        SubqueryDecorrelationRule(),
    ]

