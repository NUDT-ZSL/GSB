from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from .config import KernelConfig, QuerySpec, TableSpec
from .ledger import (
    append_ledger,
    connect_database,
    fetch_active_summary,
    initialize_store,
    insert_summary,
    next_version,
    query_ledger,
    table_columns,
    table_exists,
)
from .planner import (
    PlannerError,
    QueryExecutionError,
    build_plan,
    execute_query_with_digest,
    native_query_plan,
)
from .sampling import fetch_sample_rows
from .stats import build_equi_depth_histogram, estimate_ndv, stale_degree
from .util import as_non_negative_int, quote_ident, utc_now


MISSING = object()


@dataclass(frozen=True)
class RunOptions:
    sample_budget: int | None = None
    bucket_count: int | None = None
    change_rate_threshold: float | None = None
    stale_threshold: float | None = None
    low_cardinality_threshold: int | None = None
    sample_seed: int | None = None


def _error(
    code: str,
    message: str,
    *,
    table: str | None = None,
    column: str | None = None,
    query: str | None = None,
    **detail: Any,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "code": code,
        "message": message,
        "recoverable": True,
    }
    if table is not None:
        record["table"] = table
    if column is not None:
        record["column"] = column
    if query is not None:
        record["query"] = query
    record.update(detail)
    return record


def _extract_changes(entry: Any) -> tuple[Any, Any, Any]:
    if isinstance(entry, dict):
        changed = MISSING
        for key in ("changed_rows", "changed", "change_count", "changes"):
            if key in entry:
                changed = entry[key]
                break
        row_count = MISSING
        for key in ("row_count", "table_rows", "rows"):
            if key in entry:
                row_count = entry[key]
                break
        sample_budget = entry.get("sample_budget", MISSING)
        return changed, row_count, sample_budget
    if entry is not None:
        return entry, MISSING, MISSING
    return MISSING, MISSING, MISSING


def _table_row_count(connection: sqlite3.Connection, table_name: str) -> int:
    row = connection.execute(
        f"SELECT COUNT(*) AS row_count FROM {quote_ident(table_name)}"
    ).fetchone()
    return int(row["row_count"])


def _valid_column_set(
    table: TableSpec,
    actual_columns: Sequence[str],
    errors: list[dict[str, Any]],
    already_reported: set[str] | None = None,
) -> list[str]:
    actual = set(actual_columns)
    already_reported = already_reported or set()
    collected: list[str] = []
    seen: set[str] = set()
    for column in table.collect_columns:
        if column in seen:
            continue
        seen.add(column)
        if column not in actual:
            if column not in already_reported:
                errors.append(
                    _error(
                        "E_UNKNOWN_COLUMN",
                        f"column {table.name}.{column} does not exist in the database table",
                        table=table.name,
                        column=column,
                    )
                )
                already_reported.add(column)
            continue
        collected.append(column)
    return collected


def _candidate_summary(
    *,
    run_id: str,
    table: TableSpec,
    version: int,
    row_count: int,
    changed_rows: int | None,
    change_rate: float | None,
    sample_rows: int,
    sample_limit: int,
    bucket_count: int,
    low_cardinality_threshold: int,
    trigger_reason: str,
    decision: str,
    stale_comparison: Mapping[str, Any] | None,
    histograms: Mapping[str, Any],
    ndv: Mapping[str, Any],
    collected_columns: Sequence[str],
    metadata: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "table_name": table.name,
        "version": version,
        "status": "active" if decision == "REFRESH_ACCEPTED" else "rejected",
        "table_rows": row_count,
        "changed_rows": changed_rows,
        "change_rate": change_rate,
        "sample_rows": sample_rows,
        "sample_limit": sample_limit,
        "bucket_count": bucket_count,
        "low_cardinality_threshold": low_cardinality_threshold,
        "trigger_reason": trigger_reason,
        "decision": decision,
        "stale_degree": stale_comparison.get("degree") if stale_comparison else None,
        "stale_threshold": metadata.get("stale_threshold"),
        "collected_columns": list(collected_columns),
        "histograms": dict(histograms),
        "ndv": dict(ndv),
        "metadata": dict(metadata),
        "created_at": utc_now(),
    }


def _summary_public(summary: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if summary is None:
        return None
    keys = (
        "version",
        "status",
        "table_rows",
        "sample_rows",
        "sample_limit",
        "bucket_count",
        "trigger_reason",
        "decision",
        "stale_degree",
        "created_at",
    )
    return {key: summary.get(key) for key in keys if key in summary}


def _table_stale_risk(
    *,
    outcome_status: str,
    trigger_reason: str,
    decision: str,
    old_version: int | None,
    active_version: int | None,
    change_rate: float | None,
    change_threshold: float,
    stale_value: float | None,
    stale_threshold: float,
) -> dict[str, Any] | None:
    if outcome_status == "refreshed":
        return None
    if outcome_status == "error":
        reason = "TABLE_STATISTICS_REJECTED"
    elif trigger_reason == "CHANGE_RATE_BELOW_THRESHOLD":
        reason = "CHANGE_RATE_BELOW_THRESHOLD"
    elif decision == "REFRESH_REJECTED_KEEP_OLD":
        reason = "STALE_DEGREE_BELOW_THRESHOLD"
    else:
        reason = "ACTIVE_SUMMARY_REUSED"
    return {
        "status": "stale_risk",
        "reason": reason,
        "active_summary_version": active_version if active_version is not None else old_version,
        "change_rate": change_rate,
        "change_rate_threshold": change_threshold,
        "stale_degree": stale_value,
        "stale_threshold": stale_threshold,
        "explanation": (
            "The active summary was not replaced; query plans that use it retain "
            "a traceable staleness risk."
        ),
    }


def process_table(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    table: TableSpec,
    changes_entry: Any,
    config: KernelConfig,
    options: RunOptions,
    old_summary: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    table_errors: list[dict[str, Any]] = []
    ledger_events: list[dict[str, Any]] = []
    change_threshold = (
        options.change_rate_threshold
        if options.change_rate_threshold is not None
        else config.change_rate_threshold
    )
    stale_threshold = (
        options.stale_threshold
        if options.stale_threshold is not None
        else config.stale_threshold
    )
    low_cardinality_threshold = (
        options.low_cardinality_threshold
        if options.low_cardinality_threshold is not None
        else config.low_cardinality_threshold
    )
    sample_seed = options.sample_seed if options.sample_seed is not None else config.sample_seed

    if not table_exists(connection, table.name):
        table_errors.append(
            _error(
                "E_TABLE_NOT_FOUND",
                f"table {table.name} does not exist",
                table=table.name,
            )
        )
        return (
            {
                "table": table.name,
                "status": "error",
                "decision": "REJECTED",
                "trigger_reason": "TABLE_NOT_FOUND",
                "collected": False,
                "sample_rows": 0,
                "active_before_version": old_summary.get("version") if old_summary else None,
                "active_after_version": old_summary.get("version") if old_summary else None,
                "errors": table_errors,
                "stale_risk": _table_stale_risk(
                    outcome_status="error",
                    trigger_reason="TABLE_NOT_FOUND",
                    decision="REJECTED",
                    old_version=old_summary.get("version") if old_summary else None,
                    active_version=old_summary.get("version") if old_summary else None,
                    change_rate=None,
                    change_threshold=change_threshold,
                    stale_value=None,
                    stale_threshold=stale_threshold,
                ),
            },
            ledger_events,
        )

    actual_columns = table_columns(connection, table.name)
    column_errors: list[dict[str, Any]] = []
    missing_definition_columns = set(table.column_names) - set(actual_columns)
    for column in sorted(missing_definition_columns):
        column_errors.append(
            _error(
                "E_UNKNOWN_COLUMN",
                f"column {table.name}.{column} does not exist in the database table",
                table=table.name,
                column=column,
            )
        )
    collected_columns = _valid_column_set(
        table,
        actual_columns,
        column_errors,
        already_reported=set(missing_definition_columns),
    )
    table_errors.extend(column_errors)
    if not collected_columns:
        table_errors.append(
            _error(
                "E_NO_VALID_COLUMNS",
                f"table {table.name} has no valid columns left for statistics collection",
                table=table.name,
            )
        )

    changed_raw, row_count_raw, entry_budget_raw = _extract_changes(changes_entry)
    if changed_raw is MISSING:
        table_errors.append(
            _error(
                "E_MISSING_CHANGE_COUNT",
                f"change count is missing for table {table.name}",
                table=table.name,
            )
        )
        changed_rows = None
    else:
        changed_rows = as_non_negative_int(changed_raw)
        if changed_rows is None:
            table_errors.append(
                _error(
                    "E_INVALID_CHANGE_COUNT",
                    f"change count for table {table.name} must be a non-negative integer",
                    table=table.name,
                    value=changed_raw,
                )
            )

    actual_row_count = _table_row_count(connection, table.name)
    declared_row_count = as_non_negative_int(row_count_raw) if row_count_raw is not MISSING else None
    if row_count_raw is not MISSING and declared_row_count is None:
        table_errors.append(
            _error(
                "E_INVALID_ROW_COUNT",
                f"row count for table {table.name} must be a non-negative integer",
                table=table.name,
                value=row_count_raw,
            )
        )
    row_count_for_rate = declared_row_count if declared_row_count is not None else actual_row_count

    if options.sample_budget is not None:
        sample_limit = options.sample_budget
    elif entry_budget_raw is not MISSING:
        converted_budget = as_non_negative_int(entry_budget_raw)
        if converted_budget is None:
            table_errors.append(
                _error(
                    "E_INVALID_SAMPLE_BUDGET",
                    f"sample budget for table {table.name} must be a non-negative integer",
                    table=table.name,
                    value=entry_budget_raw,
                )
            )
            sample_limit = table.sample_limit
        else:
            sample_limit = converted_budget
    else:
        sample_limit = table.sample_limit

    if sample_limit == 0:
        table_errors.append(
            _error(
                "E_ZERO_SAMPLE_BUDGET",
                f"sample budget is zero for table {table.name}",
                table=table.name,
            )
        )
    elif sample_limit < 0:
        table_errors.append(
            _error(
                "E_INVALID_SAMPLE_BUDGET",
                f"sample budget for table {table.name} must not be negative",
                table=table.name,
            )
        )

    bucket_count = (
        options.bucket_count if options.bucket_count is not None else table.bucket_count
    )
    if bucket_count <= 0:
        table_errors.append(
            _error(
                "E_INVALID_BUCKET_COUNT",
                f"bucket count for table {table.name} must be positive",
                table=table.name,
            )
        )

    change_rate = None
    if changed_rows is not None:
        if row_count_for_rate > 0:
            change_rate = changed_rows / row_count_for_rate
        elif changed_rows == 0:
            change_rate = 0.0
        else:
            table_errors.append(
                _error(
                    "E_INVALID_ROW_COUNT",
                    f"table {table.name} reports rows but its row count is zero",
                    table=table.name,
                )
            )

    blocking_errors = [
        error for error in table_errors if error.get("code") != "E_UNKNOWN_COLUMN"
    ]
    if blocking_errors or not collected_columns:
        # Configuration/input errors reject this table, but never stop other tables.
        for error in table_errors:
            append_ledger(
                connection,
                run_id=run_id,
                event="table_statistics_rejected",
                table_name=table.name,
                version=old_summary.get("version") if old_summary else None,
                trigger_reason="INPUT_VALIDATION",
                decision="REJECTED",
                business_code=error["code"],
                detail=error,
            )
        ledger_events = [
            event
            for event in query_ledger(connection, table_name=table.name, limit=10000)
            if event.get("run_id") == run_id
        ]
        return (
            {
                "table": table.name,
                "status": "error",
                "decision": "REJECTED",
                "trigger_reason": "INPUT_VALIDATION",
                "collected": False,
                "change_rate": change_rate,
                "change_rate_threshold": change_threshold,
                "sample_rows": 0,
                "sample_limit": sample_limit,
                "active_before_version": old_summary.get("version") if old_summary else None,
                "active_after_version": old_summary.get("version") if old_summary else None,
                "errors": table_errors,
                "stale_risk": _table_stale_risk(
                    outcome_status="error",
                    trigger_reason="INPUT_VALIDATION",
                    decision="REJECTED",
                    old_version=old_summary.get("version") if old_summary else None,
                    active_version=old_summary.get("version") if old_summary else None,
                    change_rate=change_rate,
                    change_threshold=change_threshold,
                    stale_value=None,
                    stale_threshold=stale_threshold,
                ),
            },
            ledger_events,
        )

    for error in column_errors:
        append_ledger(
            connection,
            run_id=run_id,
            event="column_statistics_rejected",
            table_name=table.name,
            version=old_summary.get("version") if old_summary else None,
            trigger_reason="INPUT_VALIDATION",
            decision="COLUMN_REJECTED",
            business_code=error["code"],
            detail=error,
        )

    trigger_reason: str
    if old_summary is None:
        trigger_reason = "NO_ACTIVE_SUMMARY"
    elif change_rate is not None and change_rate < change_threshold:
        trigger_reason = "CHANGE_RATE_BELOW_THRESHOLD"
    else:
        trigger_reason = "CHANGE_RATE_THRESHOLD_MET"

    if trigger_reason == "CHANGE_RATE_BELOW_THRESHOLD":
        append_ledger(
            connection,
            run_id=run_id,
            event="collection_skipped",
            table_name=table.name,
            version=old_summary.get("version") if old_summary else None,
            trigger_reason=trigger_reason,
            decision="REUSE_OLD_SUMMARY",
            collected_columns=collected_columns,
            sample_rows=0,
            detail={
                "change_rate": change_rate,
                "change_rate_threshold": change_threshold,
                "row_count_for_rate": row_count_for_rate,
                "actual_row_count": actual_row_count,
                "reason": "change rate is below the relative threshold",
            },
        )
        ledger_events = [
            event
            for event in query_ledger(connection, table_name=table.name, limit=10000)
            if event.get("run_id") == run_id
        ]
        return (
            {
                "table": table.name,
                "status": "reused",
                "decision": "REUSE_OLD_SUMMARY",
                "trigger_reason": trigger_reason,
                "collected": False,
                "collect_reason_not_triggered": (
                    f"change_rate {change_rate:.6f} < threshold {change_threshold:.6f}"
                ),
                "change_rate": change_rate,
                "change_rate_threshold": change_threshold,
                "changed_rows": changed_rows,
                "declared_row_count": declared_row_count,
                "actual_row_count": actual_row_count,
                "sample_rows": 0,
                "sample_limit": sample_limit,
                "active_before_version": old_summary.get("version") if old_summary else None,
                "active_after_version": old_summary.get("version") if old_summary else None,
                "active_summary": _summary_public(old_summary),
                "errors": list(column_errors),
                "stale_risk": _table_stale_risk(
                    outcome_status="reused",
                    trigger_reason=trigger_reason,
                    decision="REUSE_OLD_SUMMARY",
                    old_version=old_summary.get("version") if old_summary else None,
                    active_version=old_summary.get("version") if old_summary else None,
                    change_rate=change_rate,
                    change_threshold=change_threshold,
                    stale_value=None,
                    stale_threshold=stale_threshold,
                ),
            },
            ledger_events,
        )

    sample_rows = fetch_sample_rows(
        connection,
        table.name,
        collected_columns,
        sample_limit,
        sample_seed,
    )
    histograms: dict[str, Any] = {}
    ndv: dict[str, Any] = {}
    for column in collected_columns:
        values = [row.get(column) for row in sample_rows]
        histograms[column] = build_equi_depth_histogram(values, bucket_count)
        ndv[column] = estimate_ndv(
            values,
            actual_row_count,
            low_cardinality_threshold=low_cardinality_threshold,
        )

    if old_summary is None:
        stale_comparison = {
            "degree": 1.0,
            "columns": {},
            "reason": "NO_ACTIVE_SUMMARY",
        }
        decision = "REFRESH_ACCEPTED"
    else:
        stale_comparison = stale_degree(
            old_summary.get("histograms", {}),
            old_summary.get("ndv", {}),
            histograms,
            ndv,
        )
        decision = (
            "REFRESH_ACCEPTED"
            if float(stale_comparison["degree"]) > stale_threshold
            else "REFRESH_REJECTED_KEEP_OLD"
        )

    version = next_version(connection, table.name)
    metadata = {
        "actual_row_count": actual_row_count,
        "declared_row_count": declared_row_count,
        "row_count_for_rate": row_count_for_rate,
        "sample_seed": sample_seed,
        "sample_method": "deterministic_rowid_hash_limit",
        "sample_scope": "one shared row set for every collected column",
        "histogram_assignment": "sorted_rank",
        "change_rate_threshold": change_threshold,
        "stale_threshold": stale_threshold,
        "low_cardinality_threshold": low_cardinality_threshold,
        "stale_comparison": stale_comparison,
    }
    candidate = _candidate_summary(
        run_id=run_id,
        table=table,
        version=version,
        row_count=actual_row_count,
        changed_rows=changed_rows,
        change_rate=change_rate,
        sample_rows=len(sample_rows),
        sample_limit=sample_limit,
        bucket_count=bucket_count,
        low_cardinality_threshold=low_cardinality_threshold,
        trigger_reason=trigger_reason,
        decision=decision,
        stale_comparison=stale_comparison,
        histograms=histograms,
        ndv=ndv,
        collected_columns=collected_columns,
        metadata=metadata,
    )

    append_ledger(
        connection,
        run_id=run_id,
        event="candidate_collected",
        table_name=table.name,
        version=version,
        trigger_reason=trigger_reason,
        decision="CANDIDATE_COLLECTED",
        collected_columns=collected_columns,
        sample_rows=len(sample_rows),
        stale_degree=stale_comparison.get("degree"),
        detail={
            "change_rate": change_rate,
            "change_rate_threshold": change_threshold,
            "stale_threshold": stale_threshold,
            "sample_limit": sample_limit,
            "bucket_count": bucket_count,
            "actual_row_count": actual_row_count,
        },
    )
    insert_summary(connection, candidate)

    if decision == "REFRESH_ACCEPTED":
        append_ledger(
            connection,
            run_id=run_id,
            event="summary_refreshed",
            table_name=table.name,
            version=version,
            trigger_reason=trigger_reason,
            decision=decision,
            collected_columns=collected_columns,
            sample_rows=len(sample_rows),
            stale_degree=stale_comparison.get("degree"),
            detail={
                "stale_degree": stale_comparison.get("degree"),
                "stale_threshold": stale_threshold,
                "previous_version": old_summary.get("version") if old_summary else None,
            },
        )
        outcome_status = "refreshed"
    else:
        append_ledger(
            connection,
            run_id=run_id,
            event="summary_refresh_rejected",
            table_name=table.name,
            version=version,
            trigger_reason=trigger_reason,
            decision=decision,
            collected_columns=collected_columns,
            sample_rows=len(sample_rows),
            stale_degree=stale_comparison.get("degree"),
            detail={
                "stale_degree": stale_comparison.get("degree"),
                "stale_threshold": stale_threshold,
                "active_version_kept": old_summary.get("version") if old_summary else None,
            },
        )
        outcome_status = "reused"

    active_after = fetch_active_summary(connection, table.name)
    ledger_events = [
        event
        for event in query_ledger(connection, table_name=table.name, limit=10000)
        if event.get("run_id") == run_id
    ]
    return (
        {
            "table": table.name,
            "status": outcome_status,
            "decision": decision,
            "trigger_reason": trigger_reason,
            "collected": True,
            "change_rate": change_rate,
            "change_rate_threshold": change_threshold,
            "changed_rows": changed_rows,
            "declared_row_count": declared_row_count,
            "actual_row_count": actual_row_count,
            "sample_rows": len(sample_rows),
            "sample_limit": sample_limit,
            "bucket_count": bucket_count,
            "collected_columns": collected_columns,
            "active_before_version": old_summary.get("version") if old_summary else None,
            "active_after_version": active_after.get("version") if active_after else None,
            "active_summary": _summary_public(active_after),
            "candidate_summary": {
                "version": version,
                "status": candidate["status"],
                "decision": decision,
                "sample_rows": candidate["sample_rows"],
                "table_rows": candidate["table_rows"],
                "bucket_count": candidate["bucket_count"],
                "columns": collected_columns,
                "histograms": histograms,
                "ndv": ndv,
                "stale_comparison": stale_comparison,
            },
            "errors": list(column_errors),
            "stale_risk": _table_stale_risk(
                outcome_status=outcome_status,
                trigger_reason=trigger_reason,
                decision=decision,
                old_version=old_summary.get("version") if old_summary else None,
                active_version=active_after.get("version") if active_after else None,
                change_rate=change_rate,
                change_threshold=change_threshold,
                stale_value=float(stale_comparison.get("degree")),
                stale_threshold=stale_threshold,
            ),
        },
        ledger_events,
    )


def _selected_path(
    plan: Mapping[str, Any] | None,
    *,
    error: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    if plan is None:
        if error is not None and error.get("code") == "NO_PRIOR_SUMMARY":
            return None
        if error is None:
            return None
        return {
            "access_path": None,
            "estimated_rows": None,
            "estimated_cost": None,
            "summary_version": None,
            "error": dict(error),
        }
    chosen = plan["chosen"]
    return {
        "access_path": chosen.get("access_path"),
        "kind": chosen.get("kind"),
        "index_name": chosen.get("index_name"),
        "estimated_rows": chosen.get("estimated_rows"),
        "estimated_cost": chosen.get("estimated_cost"),
        "estimated_result_rows": chosen.get("estimated_result_rows"),
        "summary_version": plan.get("summary_version"),
        "explain": chosen.get("explain"),
    }


def process_query(
    connection: sqlite3.Connection,
    *,
    database: str | Path,
    query: QuerySpec,
    old_summary: Mapping[str, Any] | None,
    after_summary: Mapping[str, Any] | None,
    table_outcomes: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    plan_before = None
    plan_after = None
    plan_before_error = None
    plan_after_error = None

    try:
        plan_before = build_plan(connection, query, old_summary)
    except PlannerError as exc:
        if exc.code == "E_NO_ACTIVE_SUMMARY" and old_summary is None and after_summary is not None:
            plan_before_error = {
                "code": "NO_PRIOR_SUMMARY",
                "message": "no summary existed before this bootstrap run",
            }
        else:
            plan_before_error = exc.as_error()
            errors.append(
                _error(
                    exc.code,
                    exc.message,
                    table=query.table,
                    query=query.id,
                )
            )

    try:
        plan_after = build_plan(connection, query, after_summary)
    except PlannerError as exc:
        plan_after_error = exc.as_error()
        errors.append(
            _error(
                exc.code,
                exc.message,
                table=query.table,
                query=query.id,
            )
        )

    before_execution = None
    after_execution = None
    execution_error = None
    try:
        before_execution = execute_query_with_digest(database, query.sql, query.params)
    except QueryExecutionError as exc:
        execution_error = exc.as_error()
        errors.append(_error(exc.code, exc.message, table=query.table, query=query.id))

    try:
        after_execution = execute_query_with_digest(database, query.sql, query.params)
    except QueryExecutionError as exc:
        if execution_error is None:
            execution_error = exc.as_error()
        errors.append(_error(exc.code, exc.message, table=query.table, query=query.id))

    consistent = (
        before_execution is not None
        and after_execution is not None
        and before_execution["row_count"] == after_execution["row_count"]
        and before_execution["digest"] == after_execution["digest"]
        and before_execution["rows"] == after_execution["rows"]
    )
    rollback_required = False
    if before_execution is not None and after_execution is not None and not consistent:
        rollback_required = True
        errors.append(
            _error(
                "E_QUERY_RESULT_MISMATCH",
                f"query {query.id} returned a different ordered row set after refresh",
                table=query.table,
                query=query.id,
            )
        )

    native_plan = None
    native_plan_error = None
    try:
        native_plan = native_query_plan(database, query.sql, query.params)
    except QueryExecutionError as exc:
        native_plan_error = exc.as_error()
        errors.append(_error(exc.code, exc.message, table=query.table, query=query.id))

    before_path = _selected_path(plan_before, error=plan_before_error)
    after_path = _selected_path(plan_after, error=plan_after_error)
    access_path_changed = bool(
        before_path
        and after_path
        and before_path.get("access_path") != after_path.get("access_path")
    )
    cost_changed = bool(
        before_path
        and after_path
        and before_path.get("estimated_cost") != after_path.get("estimated_cost")
    )
    table_outcome = table_outcomes.get(query.table, {})

    record = {
        "query_id": query.id,
        "description": query.description,
        "table": query.table,
        "before": before_path,
        "after": after_path,
        "access_path_changed": access_path_changed,
        "estimated_cost_changed": cost_changed,
        "estimated_cost_delta": (
            round(
                float(after_path.get("estimated_cost") or 0)
                - float(before_path.get("estimated_cost") or 0),
                3,
            )
            if before_path and after_path
            else None
        ),
        "selection_rule": (
            plan_after.get("selection_rule") if plan_after else None
        ),
        "before_candidates": plan_before.get("candidates") if plan_before else [],
        "after_candidates": plan_after.get("candidates") if plan_after else [],
        "before_execution": (
            {
                "row_count": before_execution["row_count"],
                "digest": before_execution["digest"],
                "summary_scope": "active summary at run start",
            }
            if before_execution
            else None
        ),
        "after_execution": (
            {
                "row_count": after_execution["row_count"],
                "digest": after_execution["digest"],
                "summary_scope": "active summary after refresh decision",
            }
            if after_execution
            else None
        ),
        "result_consistent": consistent,
        "rollback_required": rollback_required,
        "native_sqlite_plan": native_plan,
        "native_sqlite_plan_error": native_plan_error,
        "stale_risk": table_outcome.get("stale_risk"),
        "errors": errors,
    }
    plan_change = {
        "query_id": query.id,
        "table": query.table,
        "before": before_path,
        "after": after_path,
        "access_path_changed": access_path_changed,
        "estimated_cost_changed": cost_changed,
        "estimated_cost_delta": record["estimated_cost_delta"],
        "result_consistent": consistent,
        "rollback_required": rollback_required,
        "stale_risk": record["stale_risk"],
    }
    return record, [plan_change]


def run_kernel(
    *,
    database: str | Path,
    config: KernelConfig,
    changes: Mapping[str, Any],
    options: RunOptions | None = None,
) -> dict[str, Any]:
    options = options or RunOptions()
    run_id = f"run-{utc_now()}-{uuid.uuid4().hex[:12]}-{config.sample_seed}"
    connection = connect_database(database, create=False)
    initialize_store(connection)
    errors: list[dict[str, Any]] = []
    try:
        old_summaries = {
            table.name: fetch_active_summary(connection, table.name)
            for table in config.tables
        }
        table_outcomes: dict[str, dict[str, Any]] = {}
        ledger_events: list[dict[str, Any]] = []
        changes_tables = changes.get("tables", {})

        for table in config.tables:
            changes_entry = (
                changes_tables.get(table.name)
                if isinstance(changes_tables, Mapping) and table.name in changes_tables
                else MISSING
            )
            outcome, table_ledger = process_table(
                connection,
                run_id=run_id,
                table=table,
                changes_entry=None if changes_entry is MISSING else changes_entry,
                config=config,
                options=options,
                old_summary=old_summaries.get(table.name),
            )
            table_outcomes[table.name] = outcome
            ledger_events.extend(table_ledger)
            errors.extend(outcome.get("errors", []))

        after_summaries = {
            table.name: fetch_active_summary(connection, table.name)
            for table in config.tables
        }
        query_results: list[dict[str, Any]] = []
        plan_changes: list[dict[str, Any]] = []
        for query in config.queries:
            query_record, query_plan_changes = process_query(
                connection,
                database=database,
                query=query,
                old_summary=old_summaries.get(query.table),
                after_summary=after_summaries.get(query.table),
                table_outcomes=table_outcomes,
            )
            query_results.append(query_record)
            plan_changes.extend(query_plan_changes)
            errors.extend(query_record.get("errors", []))

        if not ledger_events:
            ledger_events = [
                event
                for event in query_ledger(connection, limit=10000)
                if event.get("run_id") == run_id
            ]

        business_codes = sorted({error["code"] for error in errors})
        rollback_required = any(
            query.get("rollback_required") for query in query_results
        )
        if rollback_required:
            exit_code = 4
            status = "rollback_required"
        elif errors:
            exit_code = 3
            status = "partial"
        else:
            exit_code = 0
            status = "ok"

        return {
            "status": status,
            "exit_code": exit_code,
            "run_id": run_id,
            "database": str(database),
            "config": config.source_path,
            "changes_file": changes.get("path"),
            "sample_seed": (
                options.sample_seed
                if options.sample_seed is not None
                else config.sample_seed
            ),
            "thresholds": {
                "change_rate": (
                    options.change_rate_threshold
                    if options.change_rate_threshold is not None
                    else config.change_rate_threshold
                ),
                "stale": (
                    options.stale_threshold
                    if options.stale_threshold is not None
                    else config.stale_threshold
                ),
                "low_cardinality": (
                    options.low_cardinality_threshold
                    if options.low_cardinality_threshold is not None
                    else config.low_cardinality_threshold
                ),
            },
            "business_codes": business_codes,
            "tables": table_outcomes,
            "queries": query_results,
            "plan_changes": plan_changes,
            "ledger_events": ledger_events,
            "errors": errors,
        }
    finally:
        connection.close()
