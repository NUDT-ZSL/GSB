"""End-to-end preparation, rewriting, evaluation and audit report assembly."""

from __future__ import annotations

import hashlib
import json
import time

from . import ENGINE_VERSION
from .data import SCHEMA_VERSION, data_version, validate_with_sqlite
from .engine import RewriteBudget, RewriteEngine
from .errors import QueryError
from .executor import PlanExecutor, compare_results
from .normalizer import normalize_plan
from .plan import plan_signature, render_plan
from .sql_parser import parse_and_build


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def config_signature(budget, result_limit):
    payload = {
        "engine_version": ENGINE_VERSION,
        "schema_version": SCHEMA_VERSION,
        "budget": {
            "max_applications": budget.max_applications,
            "max_signatures": budget.max_signatures,
            "max_seconds": budget.max_seconds,
        },
        "result_display_limit": result_limit,
        "rules": [
            {"name": "predicate_pushdown", "priority": 10},
            {"name": "projection_pruning", "priority": 20},
            {"name": "join_reorder", "priority": 30},
            {"name": "subquery_decorrelation", "priority": 40},
        ],
    }
    return sha256_text(json.dumps(payload, sort_keys=True, separators=(",", ":")))


def prepare_query(sql, data_dir):
    validate_with_sqlite(data_dir, sql)
    built = parse_and_build(sql)
    normalized = normalize_plan(built.plan)
    return {
        "built": built,
        "normalized": normalized,
        "input_signature": plan_signature(normalized.plan),
    }


def error_report(query, error, *, data_version_value, config_sig):
    report = {
        "id": query["id"],
        "description": query.get("description", ""),
        "sql": query["sql"],
        "status": "rejected",
        "flags": ["rejected"],
        "error": error.to_dict() if isinstance(error, QueryError) else {
            "code": "E_INTERNAL",
            "message": str(error),
        },
        "data_version": data_version_value,
        "config_signature": config_sig,
        "normalization": None,
        "rewrite": None,
        "equivalence": {
            "all_accepted_rewrites_verified": False,
            "result_equivalent": None,
            "rollback_count": 0,
        },
        "execution": None,
    }
    return report


def analyze_prepared(
    query,
    prepared,
    data_dir,
    *,
    budget,
    result_limit,
    data_version_value,
    config_sig,
):
    started = time.perf_counter()
    normalized = prepared["normalized"]
    rewrite = RewriteEngine(budget=budget).rewrite(normalized.plan)

    executor = PlanExecutor(data_dir)
    try:
        baseline = executor.execute(normalized.plan)
        rewritten = executor.execute(rewrite["plan"])
    finally:
        executor.close()
    comparison = compare_results(baseline, rewritten, display_limit=result_limit)

    accepted = [trace for trace in rewrite["traces"] if trace["status"] == "accepted"]
    rollbacks = [trace for trace in rewrite["traces"] if trace["status"] == "rejected"]
    budget_events = [
        trace for trace in rewrite["traces"] if trace["status"] == "budget_exhausted"
    ]
    cycle_events = [
        trace for trace in rewrite["traces"] if trace["status"] == "cycle_detected"
    ]
    accepted_verified = all(
        all(check.get("passed") for check in trace.get("checks", [])) for trace in accepted
    )

    flags = []
    if rollbacks:
        flags.append("rollback")
    if cycle_events or rewrite["termination"] == "cycle":
        flags.append("cycle")
    if budget_events or rewrite["termination"] == "budget_exhausted":
        flags.append("budget_exhausted")
    if not comparison["match"]:
        flags.append("execution_mismatch")

    status = "ok"
    if rollbacks:
        status = "ok_with_rollback"
    if any(flag in flags for flag in ("cycle", "budget_exhausted", "execution_mismatch")):
        status = "issues"

    checks = []
    for trace in accepted:
        checks.append(
            {
                "seq": trace["seq"],
                "rule": trace["rule"],
                "path": trace["path"],
                "conclusion": "passed",
                "conditions": trace.get("checks", []),
            }
        )
    for trace in rollbacks:
        checks.append(
            {
                "seq": trace["seq"],
                "rule": trace["rule"],
                "path": trace["path"],
                "conclusion": "failed_rolled_back",
                "conditions": trace.get("checks", []),
                "violations": trace.get("violations", []),
            }
        )

    report = {
        "id": query["id"],
        "description": query.get("description", ""),
        "sql": query["sql"],
        "status": status,
        "flags": flags,
        "error": None,
        "input_signature": prepared["input_signature"],
        "data_version": data_version_value,
        "config_signature": config_sig,
        "normalization": {
            "before_plan": normalized.before_plan,
            "after_plan": normalized.after_plan,
            "differences": normalized.differences,
            "difference_count": len(normalized.differences),
        },
        "rewrite": {
            "initial_signature": rewrite["initial_signature"],
            "final_signature": rewrite["final_signature"],
            "plan_text": rewrite["plan_text"],
            "traces": rewrite["traces"],
            "signature_history": rewrite["history"],
            "termination": rewrite["termination"],
            "termination_detail": rewrite["termination_detail"],
            "converged": rewrite["converged"],
            "applications": rewrite["applications"],
            "rejected_proposals": rewrite["rejected"],
            "signature_count": rewrite["signature_count"],
            "elapsed_seconds": rewrite["elapsed_seconds"],
        },
        "equivalence": {
            "accepted_rewrites": len(accepted),
            "rollback_count": len(rollbacks),
            "all_accepted_rewrites_verified": accepted_verified,
            "result_equivalent": comparison["match"],
            "checks": checks,
        },
        "execution": {
            "original": _execution_payload(baseline, result_limit),
            "rewritten": _execution_payload(rewritten, result_limit),
            "comparison": comparison,
        },
        "analysis_elapsed_seconds": round(time.perf_counter() - started, 6),
    }
    return report


def _execution_payload(result, result_limit):
    end = min(result["row_count"], result_limit)
    return {
        "columns": result["columns"],
        "row_count": result["row_count"],
        "summary": result["summary"],
        "accounts": result["accounts"],
        "rows": result["rows"][:result_limit],
        "displayed_row_count": end,
        "truncated": result["row_count"] > result_limit,
        "display_range": [1 if end else 0, end],
    }


def analysis_config_signature(budget, result_limit):
    return config_signature(budget, result_limit)


def default_budget(max_applications=80, max_signatures=240, max_seconds=3.0):
    return RewriteBudget(
        max_applications=max_applications,
        max_signatures=max_signatures,
        max_seconds=max_seconds,
    )

