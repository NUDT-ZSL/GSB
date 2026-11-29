"""Command-line interface for the query rewrite audit."""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import ENGINE_VERSION
from .data import DEFAULT_SEED, SCHEMA_VERSION, data_version, ensure_assets, ensure_data
from .errors import QueryError
from .persistence import StateStore
from .pipeline import (
    analysis_config_signature,
    analyze_prepared,
    default_budget,
    error_report,
    prepare_query,
    sha256_text,
)
from .queries import load_queries, validate_query_ids
from .report import render_text_report


def build_parser():
    parser = argparse.ArgumentParser(
        prog="qrw",
        description="SQL logical-plan rewrite, equivalence audit and execution comparison.",
    )
    parser.add_argument("-q", "--queries", help="query set JSON or SQL file")
    parser.add_argument("-d", "--data-dir", default="data", help="data directory (default: data)")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="deterministic generator seed")
    parser.add_argument("--regenerate", action="store_true", help="regenerate local data and default query set")
    parser.add_argument("--state-db", help="SQLite cache path (default: <data-dir>/rewrite_state.sqlite)")
    parser.add_argument("--report-json", help="write JSON report to this path")
    parser.add_argument("--report-text", help="write stable text report to this path")
    parser.add_argument("--format", choices=("text", "json"), default="text", help="stdout format")
    parser.add_argument("--max-applications", type=int, default=80)
    parser.add_argument("--max-signatures", type=int, default=240)
    parser.add_argument("--max-rewrite-seconds", type=float, default=3.0)
    parser.add_argument("--max-result-rows", type=int, default=50, help="result display/truncation threshold")
    parser.add_argument("--strict", action="store_true", help="exit 1 when review flags or result mismatches exist")
    parser.add_argument("--generate-only", action="store_true", help="create deterministic data and query files, then exit")
    parser.add_argument("--version", action="version", version="%(prog)s " + ENGINE_VERSION)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    data_dir = os.path.abspath(args.data_dir)
    if args.max_applications < 1:
        raise SystemExit("--max-applications must be >= 1")
    if args.max_signatures < 1:
        raise SystemExit("--max-signatures must be >= 1")
    if args.max_rewrite_seconds <= 0:
        raise SystemExit("--max-rewrite-seconds must be > 0")
    if args.max_result_rows < 1:
        raise SystemExit("--max-result-rows must be >= 1")

    if args.queries:
        query_path = os.path.abspath(args.queries)
        if not os.path.exists(query_path):
            raise SystemExit("query file not found: %s" % query_path)
        ensure_data(data_dir, seed=args.seed, regenerate=args.regenerate)
    else:
        _, query_path = ensure_assets(data_dir, seed=args.seed, regenerate=args.regenerate)

    if args.generate_only:
        print("data_db=%s" % os.path.join(data_dir, "data.db"))
        print("queries=%s" % query_path)
        return 0

    try:
        queries = load_queries(query_path)
        validate_query_ids(queries)
    except Exception as error:
        raise SystemExit("invalid query set: %s" % error) from error
    if not queries:
        raise SystemExit("query set is empty")

    state_path = args.state_db or os.path.join(data_dir, "rewrite_state.sqlite")
    store = StateStore(state_path)
    version = data_version(data_dir)
    budget = default_budget(
        args.max_applications,
        args.max_signatures,
        args.max_rewrite_seconds,
    )
    config_sig = analysis_config_signature(budget, args.max_result_rows)
    reports = []
    try:
        for query in queries:
            query_hash = sha256_text(query["sql"].strip())
            try:
                prepared = prepare_query(query["sql"], data_dir)
                input_signature = prepared["input_signature"]
            except Exception as error:
                if not isinstance(error, QueryError):
                    error = QueryError("E_INTERNAL", str(error))
                prepared = None
                input_signature = ""
                cached, row = store.cache_decision(
                    query["id"],
                    query_hash=query_hash,
                    input_signature=input_signature,
                    data_version=version,
                    config_signature=config_sig,
                    engine_version=ENGINE_VERSION,
                )
                if cached["status"] == "hit":
                    report = store.load_cached_report(row)
                    report = _mark_reused(report, cached, store, row)
                    reports.append(report)
                    continue
                report = error_report(
                    query,
                    error,
                    data_version_value=version,
                    config_sig=config_sig,
                )
                report["cache"] = cached
                store.store_report(
                    report,
                    query_hash=query_hash,
                    input_signature=input_signature,
                    data_version=version,
                    config_signature=config_sig,
                    engine_version=ENGINE_VERSION,
                    steps=[],
                )
                reports.append(report)
                continue

            cached, row = store.cache_decision(
                query["id"],
                query_hash=query_hash,
                input_signature=input_signature,
                data_version=version,
                config_signature=config_sig,
                engine_version=ENGINE_VERSION,
            )
            if cached["status"] == "hit":
                report = store.load_cached_report(row)
                report = _mark_reused(report, cached, store, row)
                reports.append(report)
                continue
            try:
                report = analyze_prepared(
                    query,
                    prepared,
                    data_dir,
                    budget=budget,
                    result_limit=args.max_result_rows,
                    data_version_value=version,
                    config_sig=config_sig,
                )
            except Exception as error:
                if not isinstance(error, QueryError):
                    error = QueryError("E_INTERNAL", str(error))
                report = error_report(
                    query,
                    error,
                    data_version_value=version,
                    config_sig=config_sig,
                )
                report["input_signature"] = input_signature
            report["cache"] = cached
            steps = report["rewrite"]["traces"] if report.get("rewrite") else []
            store.store_report(
                report,
                query_hash=query_hash,
                input_signature=input_signature,
                data_version=version,
                config_signature=config_sig,
                engine_version=ENGINE_VERSION,
                steps=steps,
            )
            reports.append(report)
    finally:
        store.close()

    report = _assemble_report(data_dir, version, budget, args.max_result_rows, reports)
    text = render_text_report(report)
    if args.report_json:
        _write_json(args.report_json, report)
    if args.report_text:
        _write_text(args.report_text, text)
    if args.format == "json":
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    else:
        sys.stdout.write(text)
    if args.strict and (
        report["summary"]["issue_queries"]
        or report["summary"]["rejected"]
        or report["summary"]["mismatches"]
    ):
        return 1
    return 0


def _mark_reused(report, cached, store, row):
    reused = dict(report)
    reused["reused"] = True
    reused["cache"] = {
        **cached,
        "reuse_source": {
            "path": store.path,
            "stored_at": row["created_at"],
            "validated_by": "query_hash+input_plan_signature+data_version+analysis_config+engine_version",
        },
    }
    return reused


def _assemble_report(data_dir, version, budget, result_limit, reports):
    issue_queries = []
    for report in reports:
        flags = set(report.get("flags", []))
        if flags.intersection({"cycle", "rollback", "budget_exhausted", "execution_mismatch", "rejected"}):
            issue_queries.append(report["id"])
    summary = {
        "total": len(reports),
        "ok": sum(1 for report in reports if report.get("status") in ("ok", "ok_with_rollback")),
        "rejected": sum(1 for report in reports if report.get("status") == "rejected"),
        "cache_hits": sum(1 for report in reports if report.get("reused")),
        "recomputed": sum(1 for report in reports if not report.get("reused")),
        "cycles": sum(1 for report in reports if "cycle" in report.get("flags", [])),
        "rollbacks": sum(1 for report in reports if "rollback" in report.get("flags", [])),
        "mismatches": sum(1 for report in reports if "execution_mismatch" in report.get("flags", [])),
        "budget_exhausted": sum(
            1 for report in reports if "budget_exhausted" in report.get("flags", [])
        ),
        "issue_queries": issue_queries,
    }
    return {
        "report_version": 1,
        "engine_version": ENGINE_VERSION,
        "schema_version": SCHEMA_VERSION,
        "data": {
            "dir": data_dir,
            "version": version,
        },
        "budgets": {
            "max_applications": budget.max_applications,
            "max_signatures": budget.max_signatures,
            "max_seconds": budget.max_seconds,
            "max_result_rows": result_limit,
        },
        "summary": summary,
        "queries": reports,
    }


def _write_json(path, report):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True, default=str)
        handle.write("\n")


def _write_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


if __name__ == "__main__":
    raise SystemExit(main())

