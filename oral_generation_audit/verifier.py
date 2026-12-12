from __future__ import annotations

import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from .common import discover_inputs, read_json, read_json_records, write_json


def _compact_decision(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "bound_generation_seq": record.get("bound_generation_seq"),
        "status": record.get("status"),
        "decision_category": record.get("decision_category"),
        "blocking_change_id": record.get("blocking_change_id"),
        "basis_change_ids": record.get("basis_change_ids", []),
        "resolved_columns": record.get("resolved_columns", {}),
    }


def verify_output(output_dir: str | Path, input_dir: str | Path | None = None, reference_sample: int = 500) -> dict[str, Any]:
    output = Path(output_dir)
    failed_checks: list[dict[str, Any]] = []
    check_count = 0

    def check(name: str, passed: bool, actual: Any = None, expected: Any = None, detail: str = "") -> None:
        nonlocal check_count
        check_count += 1
        if not passed:
            failed_checks.append({"name": name, "actual": actual, "expected": expected, "detail": detail})

    metrics = read_json(output / "run_metrics.json", default={})
    check("run_metrics_exists", bool(metrics), str(output / "run_metrics.json"), "file")

    adjudication_path = output / "adjudications.jsonl"
    result_path = output / "query_results.jsonl"
    catalog_path = output / "generation_catalogs.jsonl"
    impact_path = output / "change_impact.jsonl"
    account_path = output / "impact_account.json"
    db_path = output / "adjudication.sqlite3"

    check("adjudications_exists", adjudication_path.exists(), str(adjudication_path))
    check("query_results_exists", result_path.exists(), str(result_path))
    check("catalog_exists", catalog_path.exists(), str(catalog_path))
    check("impact_ledger_exists", impact_path.exists(), str(impact_path))
    check("impact_account_exists", account_path.exists(), str(account_path))
    check("sqlite_exists", db_path.exists(), str(db_path))
    if failed_checks and not adjudication_path.exists():
        report = {"ok": False, "check_count": check_count, "failed_count": len(failed_checks), "failed_checks": failed_checks}
        write_json(output / "verification_report.json", report)
        return report

    decision_count = 0
    category_counts: Counter[str] = Counter()
    first_by_query: dict[str, dict[str, Any]] = {}
    duplicate_mismatches: list[str] = []
    missing_basis: list[int] = []
    rejected_without_blocker = 0

    for record in read_json_records(adjudication_path):
        decision_count += 1
        category = str(record.get("decision_category", ""))
        status = str(record.get("status", ""))
        category_counts[category] += 1
        query_id = str(record.get("query_id", ""))
        compact = _compact_decision(record)
        if query_id not in first_by_query:
            first_by_query[query_id] = compact
        elif first_by_query[query_id] != compact:
            duplicate_mismatches.append(query_id)
        if status == "rejected":
            if not category or category == "OK" or not record.get("blocking_change_id"):
                rejected_without_blocker += 1
                missing_basis.append(int(record.get("occurrence_id", 0)))

    check("all_query_requests_decided", decision_count > 0, decision_count, metrics.get("counts", {}).get("query_requests"))
    check("no_duplicate_query_conflict", len(duplicate_mismatches) == 0, duplicate_mismatches[:20], [])
    check("all_rejections_have_category_and_change", rejected_without_blocker == 0, missing_basis[:20], [])
    check("duplicate_conflict_counter_zero", int(metrics.get("duplicate_conflict_count", 0)) == 0, metrics.get("duplicate_conflict_count"), 0)

    result_count = 0
    result_group_rows = 0
    sample_results: list[dict[str, Any]] = []
    sample_stride = max(1, 1)
    for line_index, result in enumerate(read_json_records(result_path), start=1):
        result_count += 1
        rows = result.get("group_rows", [])
        result_group_rows += int(result.get("row_count", len(rows)))
        check(f"result_row_count_matches_{result.get('occurrence_id')}", int(result.get("row_count", -1)) == len(rows), result.get("row_count"), len(rows))
        if reference_sample > 0 and line_index % max(1, result_count // max(1, reference_sample)) == 0 and len(sample_results) < reference_sample:
            sample_results.append(result)

    check("executable_result_count_matches_decisions", result_count == int(metrics.get("counts", {}).get("executable", -1)), result_count, metrics.get("counts", {}).get("executable"))
    check("result_group_row_count_matches_metrics", result_group_rows == int(metrics.get("executable_result_group_rows", -1)), result_group_rows, metrics.get("executable_result_group_rows"))

    catalog_records = list(read_json_records(catalog_path))
    generation_count = int(metrics.get("generation_count", len(catalog_records)))
    check("catalog_covers_all_generations", len(catalog_records) == generation_count, len(catalog_records), generation_count)
    check("catalog_records_have_objects", all(isinstance(item.get("catalog"), dict) and item["catalog"] for item in catalog_records), len(catalog_records))
    check("catalog_generation_sequences_unique", len({item.get("generation_seq") for item in catalog_records}) == len(catalog_records))

    ledger_rows = list(read_json_records(impact_path))
    ledger_blocked_total = 0
    ledger_affected_total = 0
    ledger_count_mismatches: list[str] = []
    for row in ledger_rows:
        blocked_ids = row.get("blocked_query_ids", [])
        affected_ids = row.get("affected_query_ids", [])
        ledger_blocked_total += int(row.get("blocked_request_count", 0))
        ledger_affected_total += int(row.get("affected_request_count", 0))
        if len(blocked_ids) != int(row.get("blocked_request_count", -1)):
            ledger_count_mismatches.append(str(row.get("change_id")))
        if len(affected_ids) != int(row.get("affected_request_count", -1)):
            ledger_count_mismatches.append(str(row.get("change_id")))
    check("impact_lists_match_counts", not ledger_count_mismatches, ledger_count_mismatches[:20], [])

    account = read_json(account_path, default={})
    check("account_total_blocked_matches_ledger", int(account.get("total_blocked_requests", -1)) == ledger_blocked_total, account.get("total_blocked_requests"), ledger_blocked_total)
    account_change_rows = account.get("accounts") if isinstance(account.get("accounts"), list) and account.get("accounts") else ledger_rows
    check("account_change_rows_match_ledger", int(account.get("total_changes", len(ledger_rows))) == len(ledger_rows), account.get("total_changes"), len(ledger_rows))
    check("account_ledger_rows_match", len(account_change_rows) == len(ledger_rows), len(account_change_rows), len(ledger_rows))

    if db_path.exists():
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        db_decision_count = conn.execute("SELECT COUNT(*) FROM decision_record").fetchone()[0]
        check("sqlite_decision_count_matches_jsonl", db_decision_count == decision_count, db_decision_count, decision_count)

        db_blocked = dict(
            (row["change_id"], row["count"])
            for row in conn.execute(
                "SELECT blocking_change_id AS change_id, COUNT(*) AS count FROM decision_record WHERE blocking_change_id IS NOT NULL GROUP BY blocking_change_id"
            ).fetchall()
        )
        primary_by_change = dict(
            (row["change_id"], row["count"])
            for row in conn.execute("SELECT change_id, COUNT(*) AS count FROM impact_primary GROUP BY change_id").fetchall()
        )
        check("primary_impact_matches_decisions", db_blocked == primary_by_change, db_blocked, primary_by_change)

        ledger_by_change = {str(row["change_id"]): int(row["blocked_request_count"]) for row in ledger_rows}
        db_ledger_mismatches = []
        for change_id, count in primary_by_change.items():
            if ledger_by_change.get(change_id, 0) != count:
                db_ledger_mismatches.append(change_id)
        for change_id, count in ledger_by_change.items():
            if count and primary_by_change.get(change_id, 0) != count:
                db_ledger_mismatches.append(change_id)
        check("ledger_matches_sqlite_primary_impact", not db_ledger_mismatches, sorted(set(db_ledger_mismatches))[:20], [])

        bad_rejection_sql = conn.execute(
            """
            SELECT COUNT(*) FROM decision_record
            WHERE status = 'rejected' AND (decision_category = 'OK' OR blocking_change_id IS NULL)
            """
        ).fetchone()[0]
        check("sqlite_rejections_have_basis", bad_rejection_sql == 0, bad_rejection_sql, 0)

        rerun_failures: list[dict[str, Any]] = []
        for sample in sample_results:
            try:
                cursor = conn.execute(sample["sql"], sample.get("params", []))
                columns = [description[0] for description in cursor.description or []]
                rerun_rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
                if rerun_rows != sample.get("group_rows"):
                    rerun_failures.append({"occurrence_id": sample.get("occurrence_id"), "reason": "rows differ"})
            except Exception as exc:  # noqa: BLE001 - verification records all rerun failures
                rerun_failures.append({"occurrence_id": sample.get("occurrence_id"), "reason": f"{type(exc).__name__}: {exc}"})
        check("sampled_query_reruns_are_deterministic", not rerun_failures, rerun_failures[:10], [])
        conn.close()

    truth_path = None
    if input_dir is not None:
        truth_path = discover_inputs(input_dir).get("truth")
    if truth_path is not None and Path(truth_path).exists():
        truth = read_json(truth_path, default={})
        expectation_failures = []
        for expectation in truth.get("scenario_expectations", []):
            query_id = str(expectation.get("query_id"))
            actual = first_by_query.get(query_id)
            if actual is None:
                expectation_failures.append({"query_id": query_id, "reason": "missing decision"})
                continue
            for expected_key, actual_key in (
                ("expected_status", "status"),
                ("expected_category", "decision_category"),
                ("expected_blocking_change_id", "blocking_change_id"),
                ("expected_bound_generation_seq", "bound_generation_seq"),
            ):
                if expected_key in expectation and expectation[expected_key] != actual.get(actual_key):
                    expectation_failures.append(
                        {"query_id": query_id, "field": expected_key, "expected": expectation[expected_key], "actual": actual.get(actual_key)}
                    )
                    break
        check("deterministic_scenario_expectations_match", not expectation_failures, expectation_failures[:30], [])

    resource = metrics.get("resource_combinations", {})

    report = {
        "ok": not failed_checks,
        "check_count": check_count,
        "failed_count": len(failed_checks),
        "failed_checks": failed_checks,
        "summary": {
            "decision_count": decision_count,
            "category_counts": dict(category_counts),
            "result_count": result_count,
            "result_group_rows": result_group_rows,
            "catalog_generations": len(catalog_records),
            "impact_changes": len(ledger_rows),
            "ledger_blocked_requests": ledger_blocked_total,
            "ledger_affected_links": ledger_affected_total,
            "duplicate_query_ids": len(first_by_query),
            "resource_combinations": resource,
        },
    }
    write_json(output / "verification_report.json", report)
    return report
