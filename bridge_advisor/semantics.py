"""Semantic safety rules for the three rewrite families."""

from __future__ import annotations

from collections import defaultdict

from .model import CandidateSpec, ColumnRef, ParsedQuery, SemanticCheck

RULE_NULL_PUSHDOWN = "E_NULL_PUSHDOWN"
RULE_CROSS_TABLE_OR = "E_CROSS_TABLE_DISJUNCTION"
RULE_PROJECTION_EXTERNAL = "E_PROJECTION_EXTERNAL_REF"
RULE_AGG_DISTINCT = "E_AGG_DISTINCT"
RULE_AGG_JOIN = "E_AGG_JOIN_CARDINALITY"
RULE_AGG_NOT_APPLICABLE = "E_AGG_NOT_APPLICABLE"
RULE_PUSH_MISSING = "E_PUSH_PREDICATE_MISSING"
RULE_PUSH_UNKNOWN = "E_PUSH_PREDICATE_UNKNOWN"


def _merge_rules(rules: list[str], details: list[str]) -> SemanticCheck:
    if not rules:
        return SemanticCheck(True, (), "语义检查通过")
    return SemanticCheck(False, tuple(rules), "；".join(details))


def _check_predicate_pushdown(
    parsed: ParsedQuery,
    candidate: CandidateSpec,
) -> SemanticCheck:
    rules: list[str] = []
    details: list[str] = []
    if not candidate.pushed_conjunct_ids:
        return SemanticCheck(
            False,
            (RULE_PUSH_MISSING,),
            "谓词下推候选没有声明任何合取谓词",
        )
    for predicate_id in candidate.pushed_conjunct_ids:
        conjunct = parsed.conjunct(predicate_id)
        if conjunct is None:
            if RULE_PUSH_UNKNOWN not in rules:
                rules.append(RULE_PUSH_UNKNOWN)
                details.append(f"引用了不存在的谓词标识 {predicate_id}")
            continue
        if any(branch.null_sensitive for branch in conjunct.branches):
            if RULE_NULL_PUSHDOWN not in rules:
                rules.append(RULE_NULL_PUSHDOWN)
                details.append(
                    f"{predicate_id} 含 NULL 比较({conjunct.text})，下推会改变空值语义"
                )
        union_tables = {table for branch in conjunct.branches for table in branch.tables}
        if len(union_tables) > 1 or any(len(branch.tables) > 1 for branch in conjunct.branches):
            if RULE_CROSS_TABLE_OR not in rules:
                rules.append(RULE_CROSS_TABLE_OR)
                details.append(
                    f"{predicate_id} 的析取涉及跨表分支，整枝不可下推"
                )
    return _merge_rules(rules, details)


def _external_projection_refs(
    parsed: ParsedQuery,
    candidate: CandidateSpec,
) -> dict[str, set[str]]:
    external: dict[str, set[str]] = defaultdict(set)
    for ref in parsed.select_refs + parsed.group_refs + parsed.order_refs + parsed.having_refs:
        external[ref.alias].add(ref.column.lower())
    for ref in parsed.join_refs:
        external[ref.alias].add(ref.column.lower())
    pushed_ids = set(candidate.pushed_conjunct_ids)
    for conjunct in parsed.where_conjuncts:
        if conjunct.predicate_id in pushed_ids:
            continue
        for ref in conjunct.refs:
            external[ref.alias].add(ref.column.lower())
    return external


def _check_projection(
    parsed: ParsedQuery,
    candidate: CandidateSpec,
) -> SemanticCheck:
    if not candidate.pruned_columns:
        return SemanticCheck(
            False,
            (RULE_PROJECTION_EXTERNAL,),
            "投影裁剪候选没有声明被裁剪列",
        )
    external = _external_projection_refs(parsed, candidate)
    mappings: list[tuple[str, tuple[str, ...]]] = []
    relation_aliases = {relation.table.lower(): relation.alias for relation in parsed.relations}
    for alias_or_table, columns in candidate.pruned_columns.items():
        owner = alias_or_table
        if parsed.relation(alias_or_table) is None:
            owner = relation_aliases.get(alias_or_table.lower(), alias_or_table)
        mappings.append((owner, tuple(columns)))
    violations: list[str] = []
    for owner, columns in mappings:
        for column in columns:
            if column.lower() in external.get(owner, set()):
                violations.append(f"{owner}.{column}")
    if not violations:
        return SemanticCheck(True, (), "被裁剪列未被后续表达式外部引用")
    unique = sorted(set(violations), key=lambda value: value.lower())
    return SemanticCheck(
        False,
        (RULE_PROJECTION_EXTERNAL,),
        "裁剪列仍被后续判空/聚合/排序/连接表达式使用: " + ", ".join(unique),
    )


def _check_remote_aggregate(
    parsed: ParsedQuery,
    candidate: CandidateSpec,
) -> SemanticCheck:
    del candidate
    rules: list[str] = []
    details: list[str] = []
    if not parsed.aggregate_functions:
        return SemanticCheck(
            False,
            (RULE_AGG_NOT_APPLICABLE,),
            "原查询没有聚合，远程聚合候选不适用",
        )
    if parsed.has_distinct:
        rules.append(RULE_AGG_DISTINCT)
        details.append("原查询含 DISTINCT/COUNT(DISTINCT)，副本局部聚合会改变去重基数")
    if parsed.has_join and "COUNT" in {name.upper() for name in parsed.aggregate_functions}:
        rules.append(RULE_AGG_JOIN)
        details.append("连接后的 COUNT 基数不能由副本单分支局部计数直接合成")
    return _merge_rules(rules, details)


def check_candidate(parsed: ParsedQuery, candidate: CandidateSpec) -> SemanticCheck:
    if candidate.kind == "predicate_pushdown":
        return _check_predicate_pushdown(parsed, candidate)
    if candidate.kind == "projection_prune":
        return _check_projection(parsed, candidate)
    if candidate.kind == "remote_aggregate":
        return _check_remote_aggregate(parsed, candidate)
    return SemanticCheck(False, ("E_UNKNOWN_REWRITE",), f"未知改写族 {candidate.kind}")


def projection_violation_refs(
    parsed: ParsedQuery,
    candidate: CandidateSpec,
) -> tuple[ColumnRef, ...]:
    """Return referenced columns that a projection candidate intentionally drops."""

    external = _external_projection_refs(parsed, candidate)
    dropped: list[ColumnRef] = []
    for relation in parsed.relations:
        candidate_columns = candidate.projected_columns.get(
            relation.alias,
            candidate.projected_columns.get(relation.table, ()),
        )
        projected = {column.lower() for column in candidate_columns}
        for column in external.get(relation.alias, set()):
            if column not in projected:
                table = parsed.schema.require_table(relation.table)
                original = table.column(column)
                dropped.append(
                    ColumnRef(
                        relation.alias,
                        relation.table,
                        original.name if original is not None else column,
                    )
                )
    return tuple(dropped)
