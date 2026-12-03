"""End-to-end query adjudication and result consistency checking."""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from typing import Sequence

from .catalog import build_catalog
from .cost import (
    CostModel,
    build_access_ledger,
    build_baseline_branches,
    build_candidate_branches,
    total_branch_cost,
)
from .errors import ParseError
from .model import (
    CandidateEvaluation,
    QueryAnalysis,
    QuerySpec,
    ResultComparison,
)
from .semantics import check_candidate
from .schema import SCHEMA
from .sqlparser import parse_query


def _value_repr(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, float):
        return f"{value:.10g}"
    return repr(value)


def compare_results(
    conn: sqlite3.Connection,
    reference_sql: str,
    candidate_sql: str,
) -> ResultComparison:
    """Compare column order and rows in strict row order."""

    reference_cursor = conn.execute(reference_sql)
    candidate_cursor = conn.execute(candidate_sql)
    reference_columns = tuple(
        description[0] for description in (reference_cursor.description or ())
    )
    candidate_columns = tuple(
        description[0] for description in (candidate_cursor.description or ())
    )
    reference_rows = reference_cursor.fetchall()
    candidate_rows = candidate_cursor.fetchall()
    columns_match = reference_columns == candidate_columns
    mismatches: list[str] = []
    mismatched_columns: list[str] = []
    mismatch_count = 0
    first_mismatch_row: int | None = None
    max_columns = max(len(reference_columns), len(candidate_columns), 1)
    max_rows = max(len(reference_rows), len(candidate_rows))
    for row_index in range(max_rows):
        reference_row = reference_rows[row_index] if row_index < len(reference_rows) else None
        candidate_row = candidate_rows[row_index] if row_index < len(candidate_rows) else None
        if reference_row is None or candidate_row is None:
            mismatch_count += 1
            if first_mismatch_row is None:
                first_mismatch_row = row_index + 1
            label = reference_columns[0] if reference_columns else "row"
            if label not in mismatched_columns:
                mismatched_columns.append(label)
            present = "reference" if reference_row is not None else "candidate"
            if len(mismatches) < 40:
                mismatches.append(
                    f"row={row_index + 1} missing_row={present} "
                    f"column={label}"
                )
            continue
        for column_index in range(max_columns):
            reference_value = (
                reference_row[column_index] if column_index < len(reference_row) else None
            )
            candidate_value = (
                candidate_row[column_index] if column_index < len(candidate_row) else None
            )
            column_name = (
                reference_columns[column_index]
                if column_index < len(reference_columns)
                else candidate_columns[column_index]
                if column_index < len(candidate_columns)
                else f"#{column_index + 1}"
            )
            if (
                column_index >= len(reference_row)
                or column_index >= len(candidate_row)
                or reference_value != candidate_value
            ):
                mismatch_count += 1
                if first_mismatch_row is None:
                    first_mismatch_row = row_index + 1
                if column_name not in mismatched_columns:
                    mismatched_columns.append(column_name)
                if len(mismatches) < 40:
                    mismatches.append(
                        f"row={row_index + 1} column={column_name} "
                        f"reference={_value_repr(reference_value)} "
                        f"candidate={_value_repr(candidate_value)}"
                    )
    if not columns_match and not mismatched_columns:
        for name in reference_columns:
            if name not in candidate_columns:
                mismatched_columns.append(name)
        for name in candidate_columns:
            if name not in reference_columns and name not in mismatched_columns:
                mismatched_columns.append(name)
        if not mismatched_columns:
            mismatched_columns.append("<column-order>")
        mismatch_count = max(mismatch_count, 1)
        if len(mismatches) < 40:
            mismatches.append(
                "column_structure reference="
                + "|".join(reference_columns)
                + " candidate="
                + "|".join(candidate_columns)
            )
    if len(mismatches) == 40 and mismatch_count > 40:
        mismatches.append(f"... 另有 {mismatch_count - 40} 个差异未展开")
    status = "MATCH" if mismatch_count == 0 and columns_match else "MISMATCH"
    return ResultComparison(
        status=status,
        reference_columns=reference_columns,
        candidate_columns=candidate_columns,
        reference_rows=len(reference_rows),
        candidate_rows=len(candidate_rows),
        columns_match=columns_match,
        row_order_match=(status == "MATCH"),
        mismatch_count=mismatch_count,
        first_mismatch_row=first_mismatch_row,
        mismatched_columns=tuple(mismatched_columns),
        details=tuple(mismatches),
    )


def _semantic_reason(evaluation: CandidateEvaluation) -> str:
    if evaluation.semantic.rules:
        return (
            "规则="
            + "|".join(evaluation.semantic.rules)
            + "；"
            + evaluation.semantic.detail
        )
    return evaluation.semantic.detail


def _delta_text(value: Decimal) -> str:
    if value == 0:
        return "0.000"
    return f"{value:+.3f}"


def _analyze_one(
    conn: sqlite3.Connection,
    query: QuerySpec,
    model: CostModel,
) -> QueryAnalysis:
    try:
        parsed = parse_query(
            query.sql,
            schema=SCHEMA,
            query_id=query.query_id,
            validate_conn=conn,
        )
    except ParseError as exc:
        return QueryAnalysis(
            query_id=query.query_id,
            name=query.name,
            sql=query.sql,
            parsed=None,
            parse_error=str(exc),
            decision="REJECTED_E_PARSE",
            decision_reason=str(exc),
        )

    access_ledger = build_access_ledger(conn, parsed, model)
    baseline_branches = build_baseline_branches(conn, parsed, model)
    baseline_total = total_branch_cost(baseline_branches)

    evaluations: list[CandidateEvaluation] = []
    for candidate in query.candidates:
        semantic = check_candidate(parsed, candidate)
        branches = build_candidate_branches(conn, parsed, candidate, model)
        total_cost = total_branch_cost(branches)
        evaluations.append(
            CandidateEvaluation(
                spec=candidate,
                semantic=semantic,
                branches=branches,
                total_cost_ms=total_cost,
                delta_ms=total_cost - baseline_total,
            )
        )

    semantic_rejected = [item for item in evaluations if not item.semantic.passed]
    for evaluation in semantic_rejected:
        evaluation.verdict = "REJECTED_SEMANTICS"
        evaluation.reason = _semantic_reason(evaluation)

    eligible = [
        item
        for item in evaluations
        if item.semantic.passed and item.total_cost_ms < baseline_total
    ]
    eligible.sort(key=lambda item: (item.total_cost_ms, item.spec.candidate_id))
    selected: CandidateEvaluation | None = None
    tested_candidates: list[CandidateEvaluation] = []
    for evaluation in eligible:
        tested_candidates.append(evaluation)
        comparison = compare_results(conn, query.sql, evaluation.spec.sql)
        evaluation.comparison = comparison
        if comparison.status == "MATCH":
            selected = evaluation
            break
        evaluation.verdict = "REJECTED_RESULT"
        evaluation.reason = (
            f"逐行核对失败：mismatch_count={comparison.mismatch_count}，"
            f"首处差异行={comparison.first_mismatch_row or 'NONE'}"
        )

    if selected is not None:
        selected.verdict = "ADOPTED"
        selected.reason = (
            "语义检查通过，远程代价低于原方案，且结果逐行一致"
            f"（相对原方案 {_delta_text(selected.delta_ms)} ms）"
        )
        decision = "ADOPT"
        decision_reason = (
            f"采纳 {selected.spec.candidate_id}({selected.spec.kind})："
            "所有语义通过且更便宜的候选中代价最低"
        )
        comparison = selected.comparison
        assert comparison is not None
        for evaluation in evaluations:
            if evaluation is selected or not evaluation.semantic.passed:
                continue
            if evaluation.verdict == "REJECTED_RESULT":
                continue
            evaluation.verdict = "ELIMINATED_COST"
            if evaluation.total_cost_ms < baseline_total:
                gap = evaluation.total_cost_ms - selected.total_cost_ms
                evaluation.reason = (
                    f"语义通过且更省，但比唯一裁决 {selected.spec.candidate_id} "
                    f"贵 {gap:.3f} ms"
                )
            else:
                gap = evaluation.total_cost_ms - baseline_total
                evaluation.reason = (
                    f"语义通过，但相对未改写方案代价差 {_delta_text(gap)} ms，"
                    "不满足更省条件"
                )
    else:
        decision = "KEEP_ORIGINAL"
        if semantic_rejected and not eligible:
            decision_reason = (
                "所有改写候选均未通过语义检查，拒绝改写并保留原访问路径"
            )
        elif tested_candidates:
            decision_reason = (
                "部分候选语义通过且更省，但结果逐行核对失败，保留原访问路径"
            )
        else:
            decision_reason = (
                "没有语义通过且远程代价更低的候选，保留原访问路径"
            )
        comparison = compare_results(conn, query.sql, query.sql)
        for evaluation in evaluations:
            if not evaluation.semantic.passed:
                continue
            if evaluation.verdict == "REJECTED_RESULT":
                continue
            evaluation.verdict = "ELIMINATED_COST"
            gap = evaluation.total_cost_ms - baseline_total
            evaluation.reason = (
                f"语义通过但相对原方案代价差 {_delta_text(gap)} ms；"
                "未产生有效且更省的唯一改写"
            )

    return QueryAnalysis(
        query_id=query.query_id,
        name=query.name,
        sql=query.sql,
        parsed=parsed,
        parse_error=None,
        access_ledger=access_ledger,
        baseline_branches=baseline_branches,
        baseline_total_ms=baseline_total,
        candidates=tuple(evaluations),
        decision=decision,
        selected_candidate_id=selected.spec.candidate_id if selected is not None else None,
        decision_reason=decision_reason,
        comparison=comparison,
    )


def adjudicate(
    conn: sqlite3.Connection,
    queries: Sequence[QuerySpec] | None = None,
    model: CostModel | None = None,
) -> tuple[QueryAnalysis, ...]:
    """Adjudicate each slow query in deterministic query-id order."""

    catalog = tuple(queries) if queries is not None else build_catalog()
    cost_model = model or CostModel()
    return tuple(_analyze_one(conn, query, cost_model) for query in catalog)
