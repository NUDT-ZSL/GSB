"""Structured query, predicate, and candidate representations."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Mapping

from .schema import Schema, TableSpec


@dataclass(frozen=True)
class ColumnRef:
    alias: str
    table: str
    column: str

    def label(self) -> str:
        return f"{self.alias}.{self.column}"


@dataclass(frozen=True)
class Relation:
    alias: str
    table: str
    join_type: str | None = None
    join_condition: str | None = None


@dataclass(frozen=True)
class PredicateBranch:
    branch_id: str
    text: str
    tables: tuple[str, ...]
    null_sensitive: bool
    pushable: bool
    reason: str


@dataclass(frozen=True)
class Conjunct:
    predicate_id: str
    text: str
    tables: tuple[str, ...]
    branches: tuple[PredicateBranch, ...]
    pushable: bool
    reason: str
    refs: tuple[ColumnRef, ...]


@dataclass(frozen=True)
class SelectItem:
    text: str
    output_name: str
    refs: tuple[ColumnRef, ...]
    is_aggregate: bool
    has_distinct: bool


@dataclass(frozen=True)
class ParsedQuery:
    query_id: str
    sql: str
    schema: Schema
    relations: tuple[Relation, ...]
    select_items: tuple[SelectItem, ...]
    where_conjuncts: tuple[Conjunct, ...]
    group_by: tuple[str, ...]
    having_text: str | None
    order_by: tuple[str, ...]
    limit_text: str | None
    select_distinct: bool
    aggregate_functions: tuple[str, ...]
    select_refs: tuple[ColumnRef, ...]
    where_refs: tuple[ColumnRef, ...]
    group_refs: tuple[ColumnRef, ...]
    having_refs: tuple[ColumnRef, ...]
    order_refs: tuple[ColumnRef, ...]
    join_refs: tuple[ColumnRef, ...]

    @property
    def has_join(self) -> bool:
        return len(self.relations) > 1

    @property
    def has_aggregate(self) -> bool:
        return bool(self.aggregate_functions)

    @property
    def has_distinct(self) -> bool:
        if self.select_distinct:
            return True
        return any(item.has_distinct for item in self.select_items)

    def relation(self, alias_or_table: str) -> Relation | None:
        lowered = alias_or_table.lower()
        for relation in self.relations:
            if relation.alias.lower() == lowered or relation.table.lower() == lowered:
                return relation
        return None

    def table_spec(self, alias_or_table: str) -> TableSpec | None:
        relation = self.relation(alias_or_table)
        if relation is None:
            return None
        return self.schema.table(relation.table)

    def all_refs(self) -> tuple[ColumnRef, ...]:
        merged: list[ColumnRef] = []
        seen: set[tuple[str, str]] = set()
        for group in (
            self.select_refs,
            self.where_refs,
            self.join_refs,
            self.group_refs,
            self.having_refs,
            self.order_refs,
        ):
            for ref in group:
                key = (ref.alias.lower(), ref.column.lower())
                if key not in seen:
                    seen.add(key)
                    merged.append(ref)
        return tuple(merged)

    def referenced_columns(self) -> dict[str, tuple[str, ...]]:
        by_alias: dict[str, list[str]] = {relation.alias: [] for relation in self.relations}
        seen: set[tuple[str, str]] = set()
        for ref in self.all_refs():
            key = (ref.alias.lower(), ref.column.lower())
            if key in seen:
                continue
            seen.add(key)
            by_alias[ref.alias].append(ref.column)
        return {alias: tuple(columns) for alias, columns in by_alias.items()}

    def output_width_bytes(self) -> int:
        total = 0
        for item in self.select_items:
            if item.is_aggregate:
                total += 8
                continue
            width = 0
            for ref in item.refs:
                table = self.schema.require_table(ref.table)
                column = table.column(ref.column)
                if column is not None:
                    width += column.width_bytes
            total += width if width else 8
        return total

    def conjunct(self, predicate_id: str) -> Conjunct | None:
        for item in self.where_conjuncts:
            if item.predicate_id == predicate_id:
                return item
        return None


@dataclass(frozen=True)
class CandidateSpec:
    candidate_id: str
    query_id: str
    kind: str
    description: str
    sql: str
    pushed_conjunct_ids: tuple[str, ...] = ()
    projected_columns: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    pruned_columns: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass
class QuerySpec:
    query_id: str
    name: str
    sql: str
    candidates: tuple[CandidateSpec, ...]


@dataclass(frozen=True)
class SemanticCheck:
    passed: bool
    rules: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class BranchCost:
    branch: str
    rtt_count: int
    transfer_rows: int
    transfer_width_bytes: int
    transfer_bytes: int
    backfill_pages: int
    rtt_cost_ms: Decimal
    transfer_cost_ms: Decimal
    backfill_cost_ms: Decimal
    total_cost_ms: Decimal
    detail: str


@dataclass(frozen=True)
class AccessLedgerRow:
    branch: str
    scan_rows: int
    scan_width_bytes: int
    page_size_bytes: int
    read_pages: int
    backfill_rows: int
    backfill_width_bytes: int
    backfill_pages: int
    local_read_cost_ms: Decimal
    local_backfill_cost_ms: Decimal
    local_total_cost_ms: Decimal


@dataclass(frozen=True)
class ResultComparison:
    status: str
    reference_columns: tuple[str, ...]
    candidate_columns: tuple[str, ...]
    reference_rows: int
    candidate_rows: int
    columns_match: bool
    row_order_match: bool
    mismatch_count: int
    first_mismatch_row: int | None
    mismatched_columns: tuple[str, ...]
    details: tuple[str, ...]


@dataclass
class CandidateEvaluation:
    spec: CandidateSpec
    semantic: SemanticCheck
    branches: tuple[BranchCost, ...]
    total_cost_ms: Decimal
    delta_ms: Decimal
    verdict: str = "PENDING"
    reason: str = ""
    comparison: ResultComparison | None = None


@dataclass
class QueryAnalysis:
    query_id: str
    name: str
    sql: str
    parsed: ParsedQuery | None
    parse_error: str | None
    access_ledger: tuple[AccessLedgerRow, ...] = ()
    baseline_branches: tuple[BranchCost, ...] = ()
    baseline_total_ms: Decimal = Decimal("0")
    candidates: tuple[CandidateEvaluation, ...] = ()
    decision: str = "PENDING"
    selected_candidate_id: str | None = None
    decision_reason: str = ""
    comparison: ResultComparison | None = None
