"""Deterministic page and network cost accounting."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from .model import (
    AccessLedgerRow,
    BranchCost,
    CandidateSpec,
    Conjunct,
    ParsedQuery,
    Relation,
)
from .schema import PAGE_SIZE_BYTES, SCHEMA


def ceil_pages(rows: int, row_width_bytes: int, page_size_bytes: int) -> int:
    if rows < 0 or row_width_bytes < 0:
        raise ValueError("rows and row width must be non-negative")
    if page_size_bytes <= 0:
        raise ValueError("page size must be positive")
    return (rows * row_width_bytes + page_size_bytes - 1) // page_size_bytes


@dataclass(frozen=True)
class CostModel:
    page_size_bytes: int = PAGE_SIZE_BYTES
    link_rtt_ms: Decimal = Decimal("120")
    link_bandwidth_bytes_per_ms: Decimal = Decimal("64")
    replica_backfill_page_ms: Decimal = Decimal("0.4")
    local_read_page_ms: Decimal = Decimal("0.02")
    local_backfill_page_ms: Decimal = Decimal("0.05")

    def __post_init__(self) -> None:
        if self.page_size_bytes <= 0:
            raise ValueError("page_size_bytes must be positive")
        if self.link_rtt_ms < 0:
            raise ValueError("link_rtt_ms must be non-negative")
        if self.link_bandwidth_bytes_per_ms <= 0:
            raise ValueError("link_bandwidth_bytes_per_ms must be positive")
        for value, name in (
            (self.replica_backfill_page_ms, "replica_backfill_page_ms"),
            (self.local_read_page_ms, "local_read_page_ms"),
            (self.local_backfill_page_ms, "local_backfill_page_ms"),
        ):
            if value < 0:
                raise ValueError(f"{name} must be non-negative")


def make_remote_branch(
    *,
    branch: str,
    rtt_count: int,
    transfer_rows: int,
    transfer_width_bytes: int,
    model: CostModel,
    detail: str,
) -> BranchCost:
    transfer_bytes = transfer_rows * transfer_width_bytes
    backfill_pages = ceil_pages(
        transfer_rows, transfer_width_bytes, model.page_size_bytes
    )
    rtt_cost = Decimal(rtt_count) * model.link_rtt_ms
    transfer_cost = Decimal(transfer_bytes) / model.link_bandwidth_bytes_per_ms
    backfill_cost = Decimal(backfill_pages) * model.replica_backfill_page_ms
    return BranchCost(
        branch=branch,
        rtt_count=rtt_count,
        transfer_rows=transfer_rows,
        transfer_width_bytes=transfer_width_bytes,
        transfer_bytes=transfer_bytes,
        backfill_pages=backfill_pages,
        rtt_cost_ms=rtt_cost,
        transfer_cost_ms=transfer_cost,
        backfill_cost_ms=backfill_cost,
        total_cost_ms=rtt_cost + transfer_cost + backfill_cost,
        detail=detail,
    )


def _table_row_count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])


def _conjuncts_for_alias(
    parsed: ParsedQuery,
    pushed_ids: tuple[str, ...],
    alias: str,
) -> list[Conjunct]:
    chosen: list[Conjunct] = []
    for predicate_id in pushed_ids:
        conjunct = parsed.conjunct(predicate_id)
        if conjunct is not None and len(conjunct.tables) == 1 and conjunct.tables[0] == alias:
            chosen.append(conjunct)
    return chosen


def _count_after_predicates(
    conn: sqlite3.Connection,
    relation: Relation,
    conjuncts: list[Conjunct],
    table_rows: int,
) -> int:
    if not conjuncts:
        return table_rows
    where_sql = " AND ".join(f"({conjunct.text})" for conjunct in conjuncts)
    statement = (
        f'SELECT COUNT(*) FROM "{relation.table}" AS "{relation.alias}" '
        f"WHERE {where_sql}"
    )
    return int(conn.execute(statement).fetchone()[0])


def _all_single_table_conjunct_ids(parsed: ParsedQuery, alias: str) -> tuple[str, ...]:
    return tuple(
        conjunct.predicate_id
        for conjunct in parsed.where_conjuncts
        if len(conjunct.tables) == 1 and conjunct.tables[0] == alias
    )


def build_access_ledger(
    conn: sqlite3.Connection,
    parsed: ParsedQuery,
    model: CostModel,
) -> tuple[AccessLedgerRow, ...]:
    rows: list[AccessLedgerRow] = []
    for relation in parsed.relations:
        table = parsed.schema.require_table(relation.table)
        table_rows = _table_row_count(conn, relation.table)
        scan_width = table.row_width_bytes
        read_pages = ceil_pages(table_rows, scan_width, model.page_size_bytes)
        pushed_ids = _all_single_table_conjunct_ids(parsed, relation.alias)
        conjuncts = _conjuncts_for_alias(parsed, pushed_ids, relation.alias)
        backfill_rows = _count_after_predicates(
            conn, relation, conjuncts, table_rows
        )
        backfill_width = table.row_width_bytes
        backfill_pages = ceil_pages(
            backfill_rows, backfill_width, model.page_size_bytes
        )
        read_cost = Decimal(read_pages) * model.local_read_page_ms
        backfill_cost = Decimal(backfill_pages) * model.local_backfill_page_ms
        rows.append(
            AccessLedgerRow(
                branch=f"{relation.table}[{relation.alias}]",
                scan_rows=table_rows,
                scan_width_bytes=scan_width,
                page_size_bytes=model.page_size_bytes,
                read_pages=read_pages,
                backfill_rows=backfill_rows,
                backfill_width_bytes=backfill_width,
                backfill_pages=backfill_pages,
                local_read_cost_ms=read_cost,
                local_backfill_cost_ms=backfill_cost,
                local_total_cost_ms=read_cost + backfill_cost,
            )
        )
    return tuple(rows)


def build_baseline_branches(
    conn: sqlite3.Connection,
    parsed: ParsedQuery,
    model: CostModel,
) -> tuple[BranchCost, ...]:
    branches: list[BranchCost] = []
    for relation in parsed.relations:
        table = parsed.schema.require_table(relation.table)
        table_rows = _table_row_count(conn, relation.table)
        branches.append(
            make_remote_branch(
                branch=f"{relation.table}[{relation.alias}]",
                rtt_count=1,
                transfer_rows=table_rows,
                transfer_width_bytes=table.row_width_bytes,
                model=model,
                detail="未改写：完整行宽整表拉取",
            )
        )
    return tuple(branches)


def _projection_width(
    parsed: ParsedQuery,
    candidate: CandidateSpec,
    relation: Relation,
) -> int:
    table = parsed.schema.require_table(relation.table)
    columns = candidate.projected_columns.get(relation.alias)
    if columns is None:
        columns = candidate.projected_columns.get(relation.table)
    if columns is None:
        raise ValueError(
            f"{candidate.candidate_id} 缺少分支 {relation.alias} 的投影列"
        )
    return parsed.schema.width_for_columns(table.name, columns)


def _candidate_result_rows(conn: sqlite3.Connection, sql: str) -> int:
    cursor = conn.execute(sql)
    rows = cursor.fetchall()
    return len(rows)


def build_candidate_branches(
    conn: sqlite3.Connection,
    parsed: ParsedQuery,
    candidate: CandidateSpec,
    model: CostModel,
) -> tuple[BranchCost, ...]:
    if candidate.kind == "remote_aggregate":
        output_rows = _candidate_result_rows(conn, candidate.sql)
        return (
            make_remote_branch(
                branch="aggregate[result]",
                rtt_count=1,
                transfer_rows=output_rows,
                transfer_width_bytes=parsed.output_width_bytes(),
                model=model,
                detail="副本完成聚合，仅回传聚合结果行",
            ),
        )

    branches: list[BranchCost] = []
    for relation in parsed.relations:
        table = parsed.schema.require_table(relation.table)
        table_rows = _table_row_count(conn, relation.table)
        if candidate.kind == "predicate_pushdown":
            conjuncts = _conjuncts_for_alias(
                parsed, candidate.pushed_conjunct_ids, relation.alias
            )
            transfer_rows = _count_after_predicates(
                conn, relation, conjuncts, table_rows
            )
            transfer_width = table.row_width_bytes
            detail = f"副本先应用 {len(conjuncts)} 条单表可下推谓词"
        elif candidate.kind == "projection_prune":
            transfer_rows = table_rows
            transfer_width = _projection_width(parsed, candidate, relation)
            detail = "完整行数，但只回传候选投影列"
        else:
            raise ValueError(f"未知候选类型 {candidate.kind!r}")
        branches.append(
            make_remote_branch(
                branch=f"{relation.table}[{relation.alias}]",
                rtt_count=1,
                transfer_rows=transfer_rows,
                transfer_width_bytes=transfer_width,
                model=model,
                detail=detail,
            )
        )
    return tuple(branches)


def total_branch_cost(branches: tuple[BranchCost, ...]) -> Decimal:
    return sum((branch.total_cost_ms for branch in branches), Decimal("0"))


def table_row_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        table.name: _table_row_count(conn, table.name) for table in SCHEMA.tables
    }
