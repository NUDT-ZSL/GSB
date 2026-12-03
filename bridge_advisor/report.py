"""Stable human-readable report rendering."""

from __future__ import annotations

from decimal import Decimal
from typing import Iterable

from .cost import CostModel
from .generator import GeneratedDatabase
from .model import BranchCost, QueryAnalysis, QuerySpec


def _num(value: Decimal) -> str:
    return f"{value:.3f}"


def _delta(value: Decimal) -> str:
    if value == 0:
        return "0.000"
    return f"{value:+.3f}"


def _cell(value: object) -> str:
    text = str(value).replace("\\", "\\\\").replace("|", "\\|")
    return text.replace("\r", " ").replace("\n", " ")


def _table(headers: Iterable[str], rows: Iterable[Iterable[object]]) -> list[str]:
    header_list = list(headers)
    lines = [
        "| " + " | ".join(_cell(header) for header in header_list) + " |",
        "| " + " | ".join("---" for _ in header_list) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_cell(value) for value in row) + " |")
    return lines


def _table_labels(analysis: QueryAnalysis, aliases: tuple[str, ...]) -> str:
    if analysis.parsed is None:
        return "-"
    labels: list[str] = []
    for alias in aliases:
        relation = analysis.parsed.relation(alias)
        if relation is None:
            labels.append(alias)
        else:
            labels.append(f"{alias}:{relation.table}")
    return ",".join(labels) if labels else "-"


def _plan_lines(analysis: QueryAnalysis) -> list[str]:
    parsed = analysis.parsed
    if parsed is None:
        return ["plan_nodes=NONE"]
    lines = ["plan_nodes:"]
    for relation in parsed.relations:
        table = parsed.schema.require_table(relation.table)
        lines.append(
            f"  SCAN table={relation.table} alias={relation.alias} "
            f"row_width_bytes={table.row_width_bytes}"
        )
    if parsed.where_conjuncts:
        lines.append(
            "  FILTER conjuncts="
            + "|".join(conjunct.predicate_id for conjunct in parsed.where_conjuncts)
        )
    for relation in parsed.relations[1:]:
        lines.append(
            f"  JOIN table={relation.table} alias={relation.alias} "
            f"type={relation.join_type or 'JOIN'} "
            f"on={relation.join_condition or '-'}"
        )
    if parsed.has_aggregate:
        lines.append(
            "  AGGREGATE functions="
            + "|".join(parsed.aggregate_functions)
            + " group_by="
            + "|".join(parsed.group_by or ("-",))
        )
    else:
        lines.append("  AGGREGATE none")
    lines.append(
        "  PROJECT "
        + "|".join(
            f"{item.output_name}={item.text}" for item in parsed.select_items
        )
    )
    lines.append(
        "  SORT order_by=" + ("|".join(parsed.order_by) if parsed.order_by else "-")
    )
    return lines


def _predicate_lines(analysis: QueryAnalysis) -> list[str]:
    parsed = analysis.parsed
    if parsed is None:
        return ["predicates=NONE"]
    if not parsed.where_conjuncts:
        return ["predicates=NONE"]
    lines = ["predicates:"]
    for conjunct in parsed.where_conjuncts:
        lines.append(
            f"  {conjunct.predicate_id} tables={_table_labels(analysis, conjunct.tables)} "
            f"pushable={'YES' if conjunct.pushable else 'NO'} "
            f"reason={conjunct.reason} text={conjunct.text}"
        )
        for branch in conjunct.branches:
            lines.append(
                f"    {branch.branch_id} tables={_table_labels(analysis, branch.tables)} "
                f"null_sensitive={'YES' if branch.null_sensitive else 'NO'} "
                f"pushable={'YES' if branch.pushable else 'NO'} "
                f"reason={branch.reason} text={branch.text}"
            )
    return lines


def _baseline_remote_rows(analysis: QueryAnalysis) -> list[tuple[object, ...]]:
    rows: list[tuple[object, ...]] = []
    for branch in analysis.baseline_branches:
        rows.append(_branch_row(analysis, "BASE", "unmodified", branch, Decimal("0"), "REFERENCE", "未改写远程基准"))
    return rows


def _branch_row(
    analysis: QueryAnalysis,
    candidate_id: str,
    kind: str,
    branch: BranchCost,
    delta: Decimal,
    verdict: str,
    reason: str,
) -> tuple[object, ...]:
    del kind
    return (
        analysis.query_id,
        candidate_id,
        branch.branch,
        branch.rtt_count,
        _num(branch.rtt_cost_ms),
        branch.transfer_rows,
        branch.transfer_width_bytes,
        branch.transfer_bytes,
        _num(branch.transfer_cost_ms),
        branch.backfill_pages,
        _num(branch.backfill_cost_ms),
        _num(branch.total_cost_ms),
        _delta(delta),
        verdict,
        reason,
    )


def _candidate_branch_rows(analysis: QueryAnalysis) -> list[tuple[object, ...]]:
    rows: list[tuple[object, ...]] = []
    for evaluation in analysis.candidates:
        for branch in evaluation.branches:
            rows.append(
                _branch_row(
                    analysis,
                    evaluation.spec.candidate_id,
                    evaluation.spec.kind,
                    branch,
                    evaluation.delta_ms,
                    evaluation.verdict,
                    evaluation.reason,
                )
            )
    return rows


def _consistency_lines(analysis: QueryAnalysis) -> list[str]:
    if analysis.parse_error is not None:
        return [
            "consistency_status=NOT_RUN_E_PARSE",
            "consistency_reason=E_PARSE 查询未进入估算与执行",
        ]
    comparison = analysis.comparison
    assert comparison is not None
    basis = (
        f"candidate:{analysis.selected_candidate_id}"
        if analysis.selected_candidate_id
        else "original_retained"
    )
    lines = [
        f"consistency_basis={basis}",
        f"consistency_status={comparison.status}",
        f"reference_columns={','.join(comparison.reference_columns)}",
        f"candidate_columns={','.join(comparison.candidate_columns)}",
        f"reference_rows={comparison.reference_rows}",
        f"candidate_rows={comparison.candidate_rows}",
        f"columns_match={'true' if comparison.columns_match else 'false'}",
        f"row_order_match={'true' if comparison.row_order_match else 'false'}",
        f"mismatch_count={comparison.mismatch_count}",
        "first_mismatch_row="
        + (str(comparison.first_mismatch_row) if comparison.first_mismatch_row else "NONE"),
        "mismatched_columns="
        + (",".join(comparison.mismatched_columns) if comparison.mismatched_columns else "NONE"),
    ]
    if comparison.details:
        lines.append("mismatch_details:")
        lines.extend(f"  {detail}" for detail in comparison.details)
    else:
        lines.append("mismatch_details=NONE")
    return lines


def render_report(
    *,
    generated: GeneratedDatabase,
    catalog: tuple[QuerySpec, ...],
    analyses: tuple[QueryAnalysis, ...],
    model: CostModel,
    data_digest: str,
    catalog_sha256: str,
) -> str:
    lines = [
        "# 桥梁健康监测慢查询裁决报告",
        "report_schema_version=1",
        f"generator_seed={generated.seed}",
        f"database_file={generated.path.name}",
        f"page_size_bytes={model.page_size_bytes}",
        f"link_rtt_ms={model.link_rtt_ms}",
        f"link_bandwidth_bytes_per_ms={model.link_bandwidth_bytes_per_ms}",
        f"replica_backfill_page_ms={model.replica_backfill_page_ms}",
        f"local_read_page_ms={model.local_read_page_ms}",
        f"local_backfill_page_ms={model.local_backfill_page_ms}",
        "table_rows="
        + ",".join(
            f"{name}:{count}" for name, count in generated.table_rows.items()
        ),
        f"data_sha256={data_digest}",
        f"catalog_sha256={catalog_sha256}",
        f"catalog_queries={len(catalog)}",
        "page_formula=ceil(rows*row_width_bytes/page_size_bytes)",
        "remote_formula=rtt_count*link_rtt_ms+transfer_bytes/link_bandwidth_bytes_per_ms+backfill_pages*replica_backfill_page_ms",
        "",
    ]

    for analysis in analyses:
        lines.extend(
            [
                f"## {analysis.query_id} {analysis.name}",
                f"query_id={analysis.query_id}",
                f"query_name={analysis.name}",
                "sql:",
                analysis.sql,
                "",
            ]
        )
        if analysis.parse_error is not None:
            lines.extend(
                [
                    "parse_status=REJECTED_E_PARSE",
                    f"parse_error={analysis.parse_error}",
                    "cost_estimation=SKIPPED",
                    "candidate_estimation=SKIPPED",
                    f"decision={analysis.decision}",
                    f"decision_reason={analysis.decision_reason}",
                    "access_path=REJECTED",
                    "",
                    _consistency_lines(analysis)[0],
                    _consistency_lines(analysis)[1],
                    "",
                ]
            )
            continue

        lines.extend(["parse_status=OK"])
        lines.extend(_plan_lines(analysis))
        lines.extend(_predicate_lines(analysis))
        lines.append("")
        lines.append("### 本地访问分页账目")
        lines.extend(
            _table(
                (
                    "query_id",
                    "branch",
                    "scan_rows",
                    "row_width_bytes",
                    "page_size_bytes",
                    "read_pages",
                    "backfill_rows",
                    "backfill_width_bytes",
                    "backfill_pages",
                    "local_total_cost_ms",
                ),
                (
                    (
                        analysis.query_id,
                        ledger.branch,
                        ledger.scan_rows,
                        ledger.scan_width_bytes,
                        ledger.page_size_bytes,
                        ledger.read_pages,
                        ledger.backfill_rows,
                        ledger.backfill_width_bytes,
                        ledger.backfill_pages,
                        _num(ledger.local_total_cost_ms),
                    )
                    for ledger in analysis.access_ledger
                ),
            )
        )
        lines.append("")
        lines.append("### 候选对比")
        summary_rows: list[tuple[object, ...]] = [
            (
                analysis.query_id,
                "BASE",
                "unmodified",
                "PASS",
                _num(analysis.baseline_total_ms),
                "0.000",
                "REFERENCE",
                "未改写远程基准",
            )
        ]
        for evaluation in analysis.candidates:
            summary_rows.append(
                (
                    analysis.query_id,
                    evaluation.spec.candidate_id,
                    evaluation.spec.kind,
                    "PASS" if evaluation.semantic.passed else "FAIL",
                    _num(evaluation.total_cost_ms),
                    _delta(evaluation.delta_ms),
                    evaluation.verdict,
                    evaluation.reason,
                )
            )
        lines.extend(
            _table(
                (
                    "query_id",
                    "candidate",
                    "rewrite_kind",
                    "semantic_status",
                    "remote_total_cost_ms",
                    "delta_vs_unmodified_ms",
                    "verdict",
                    "reason",
                ),
                summary_rows,
            )
        )
        lines.append("")
        lines.append("### 远程代价分项账目")
        branch_rows = _baseline_remote_rows(analysis)
        branch_rows.extend(_candidate_branch_rows(analysis))
        lines.extend(
            _table(
                (
                    "query_id",
                    "candidate",
                    "branch",
                    "rtt_count",
                    "rtt_cost_ms",
                    "transfer_rows",
                    "transfer_width_bytes",
                    "transfer_bytes",
                    "transfer_cost_ms",
                    "backfill_pages",
                    "backfill_cost_ms",
                    "total_cost_ms",
                    "delta_vs_unmodified_ms",
                    "verdict",
                    "reason",
                ),
                branch_rows,
            )
        )
        lines.append("")
        lines.append("### 唯一裁决")
        lines.append(f"decision={analysis.decision}")
        lines.append(
            "selected_candidate="
            + (analysis.selected_candidate_id or "NONE")
        )
        lines.append(f"decision_reason={analysis.decision_reason}")
        if analysis.decision == "KEEP_ORIGINAL":
            lines.append("access_path=ORIGINAL_RETAINED")
            lines.append("rejected_rewrite_reasons:")
            for evaluation in analysis.candidates:
                lines.append(
                    f"  {evaluation.spec.candidate_id} "
                    f"cost_delta={_delta(evaluation.delta_ms)}ms "
                    f"rules={'|'.join(evaluation.semantic.rules) or 'NONE'} "
                    f"reason={evaluation.reason}"
                )
        lines.append("")
        lines.append("### 结果一致性核对")
        lines.extend(_consistency_lines(analysis))
        lines.append("")

    adopted = sum(1 for analysis in analyses if analysis.decision == "ADOPT")
    kept = sum(1 for analysis in analyses if analysis.decision == "KEEP_ORIGINAL")
    parse_rejected = sum(
        1 for analysis in analyses if analysis.decision == "REJECTED_E_PARSE"
    )
    candidate_count = sum(len(analysis.candidates) for analysis in analyses)
    semantic_rejected = sum(
        1
        for analysis in analyses
        for evaluation in analysis.candidates
        if not evaluation.semantic.passed
    )
    result_rejected = sum(
        1
        for analysis in analyses
        for evaluation in analysis.candidates
        if evaluation.verdict == "REJECTED_RESULT"
    )
    consistency_matches = sum(
        1
        for analysis in analyses
        if analysis.comparison is not None and analysis.comparison.status == "MATCH"
    )
    consistency_mismatches = sum(
        1
        for analysis in analyses
        if analysis.comparison is not None and analysis.comparison.status == "MISMATCH"
    )
    lines.extend(
        [
            "## 总结",
            f"queries_total={len(analyses)}",
            f"decisions_adopted={adopted}",
            f"decisions_keep_original={kept}",
            f"decisions_rejected_e_parse={parse_rejected}",
            f"candidates_total={candidate_count}",
            f"candidates_semantic_rejected={semantic_rejected}",
            f"candidates_result_rejected={result_rejected}",
            f"consistency_matches={consistency_matches}",
            f"consistency_mismatches={consistency_mismatches}",
            "report_end=true",
        ]
    )
    return "\n".join(lines)
