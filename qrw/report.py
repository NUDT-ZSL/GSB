"""Stable human-readable report rendering."""

from __future__ import annotations

import json


def render_text_report(report):
    lines = []
    summary = report["summary"]
    lines.append("Query Rewrite Audit Report")
    lines.append("engine=%s" % report["engine_version"])
    lines.append("data_dir=%s" % report["data"]["dir"])
    lines.append("data_version=%s" % report["data"]["version"])
    lines.append(
        "summary total=%d ok=%d rejected=%d cache_hits=%d recomputed=%d cycles=%d rollbacks=%d mismatches=%d budget_exhausted=%d"
        % (
            summary["total"],
            summary["ok"],
            summary["rejected"],
            summary["cache_hits"],
            summary["recomputed"],
            summary["cycles"],
            summary["rollbacks"],
            summary["mismatches"],
            summary["budget_exhausted"],
        )
    )
    if summary["issue_queries"]:
        lines.append("review_required=%s" % ",".join(summary["issue_queries"]))
    else:
        lines.append("review_required=<none>")
    lines.append("=" * 78)

    for query in report["queries"]:
        lines.extend(_render_query(query))
        lines.append("=" * 78)
    return "\n".join(lines).rstrip() + "\n"


def _render_query(query):
    lines = []
    lines.append("[%s] %s" % (query["id"], query.get("description", "")))
    lines.append("status=%s flags=%s" % (query["status"], ",".join(query.get("flags", [])) or "<none>"))
    cache = query.get("cache", {})
    lines.append(
        "cache status=%s reason=%s"
        % (cache.get("status", "?"), cache.get("reason", "?"))
    )
    if cache.get("reuse_source"):
        source = cache["reuse_source"]
        lines.append(
            "reuse source=sqlite_cache db=%s stored_at=%s validation=%s"
            % (
                source.get("path"),
                source.get("stored_at"),
                source.get("validated_by"),
            )
        )
    if query["status"] == "rejected":
        error = query["error"]
        lines.append("error code=%s message=%s" % (error["code"], error["message"]))
        return lines

    normalization = query["normalization"]
    rewrite = query["rewrite"]
    equivalence = query["equivalence"]
    execution = query["execution"]
    lines.append(
        "normalization differences=%d" % normalization["difference_count"]
    )
    for diff in normalization["differences"]:
        lines.append(
            "  - kind=%s path=%s before=%s after=%s"
            % (diff["kind"], diff["path"], _one_line(diff["before"]), _one_line(diff["after"]))
        )
    lines.append("Normalization before plan:")
    lines.extend(_indent(normalization["before_plan"], "  "))
    lines.append("Normalized logical plan:")
    lines.extend(_indent(normalization["after_plan"], "  "))

    lines.append(
        "termination=%s converged=%s applications=%d rejected_proposals=%d signatures=%d elapsed_seconds=%s"
        % (
            rewrite["termination"],
            rewrite["converged"],
            rewrite["applications"],
            rewrite["rejected_proposals"],
            rewrite["signature_count"],
            rewrite["elapsed_seconds"],
        )
    )
    if rewrite.get("termination_detail"):
        lines.append(
            "termination_detail=%s"
            % json.dumps(rewrite["termination_detail"], ensure_ascii=False, sort_keys=True)
        )
    lines.append("Signature history:")
    for entry in rewrite.get("signature_history", []):
        lines.append(
            "  step=%s rule=%s path=%s sig=%s"
            % (
                entry.get("seq"),
                entry.get("rule"),
                entry.get("path"),
                (entry.get("signature") or "")[:16],
            )
        )
    lines.append("Rewrite trace:")
    if not rewrite["traces"]:
        lines.append("  <no rule matched>")
    for trace in rewrite["traces"]:
        lines.append(
            "  #%03d %s rule=%s path=%s before_sig=%s after_sig=%s"
            % (
                trace.get("seq", 0),
                trace.get("status", "?").upper(),
                trace.get("rule", "?"),
                trace.get("path", "?"),
                (trace.get("before_signature") or "<none>")[:16],
                (trace.get("after_signature") or trace.get("candidate_signature") or "<none>")[:16],
            )
        )
        for check in trace.get("checks", []):
            lines.append(
                "      check %s=%s"
                % (check.get("condition"), "pass" if check.get("passed") else "FAIL")
            )
        for violation in trace.get("violations", []):
            lines.append(
                "      violation %s detail=%s"
                % (violation.get("condition"), json.dumps(violation.get("detail"), ensure_ascii=False, sort_keys=True))
            )
        if trace.get("before_subtree"):
            lines.append("      before_subtree:")
            lines.extend(_indent(_one_line(trace["before_subtree"]), "        "))
        after_text = trace.get("after_subtree") or trace.get("candidate_subtree")
        if after_text:
            lines.append("      after_subtree:")
            lines.extend(_indent(_one_line(after_text), "        "))

    lines.append(
        "equivalence accepted=%d rollbacks=%d accepted_verified=%s result_equal=%s"
        % (
            equivalence["accepted_rewrites"],
            equivalence["rollback_count"],
            equivalence["all_accepted_rewrites_verified"],
            equivalence["result_equivalent"],
        )
    )
    lines.append("Rewritten logical plan:")
    lines.extend(_indent(rewrite["plan_text"], "  "))

    original = execution["original"]
    rewritten = execution["rewritten"]
    comparison = execution["comparison"]
    lines.append("Execution accounts:")
    lines.append("  original  %s" % _format_execution_summary(original))
    lines.append("  rewritten %s" % _format_execution_summary(rewritten))
    lines.append(
        "  comparison match=%s original_rows=%d rewritten_rows=%d truncated=%s"
        % (
            comparison["match"],
            comparison["original_row_count"],
            comparison["rewritten_row_count"],
            comparison["truncated"],
        )
    )
    if comparison["truncated"]:
        lines.append(
            "  truncation displayed original[%d:%d] rewritten[%d:%d] limit=%d"
            % (
                comparison["display_range"]["original"][0],
                comparison["display_range"]["original"][1],
                comparison["display_range"]["rewritten"][0],
                comparison["display_range"]["rewritten"][1],
                comparison["display_limit"],
            )
        )
    if comparison.get("first_difference"):
        lines.append(
            "  first_difference operator=%s row=%s original=%s rewritten=%s"
            % (
                comparison["first_difference_operator"],
                comparison["first_difference"]["row_index"],
                json.dumps(comparison["first_difference"]["original"], ensure_ascii=False),
                json.dumps(comparison["first_difference"]["rewritten"], ensure_ascii=False),
            )
        )
    lines.append("  columns=%s" % json.dumps(comparison["columns"], ensure_ascii=False))
    for index, original_row in enumerate(comparison["original_rows"], 1):
        rewritten_row = comparison["rewritten_rows"][index - 1] if index - 1 < len(comparison["rewritten_rows"]) else None
        lines.append(
            "  row %03d original=%s rewritten=%s"
            % (
                index,
                json.dumps(original_row, ensure_ascii=False),
                json.dumps(rewritten_row, ensure_ascii=False),
            )
        )
    lines.append("Execution accounts by operator:")
    lines.append("  original:")
    lines.extend(_render_accounts(original["accounts"]))
    lines.append("  rewritten:")
    lines.extend(_render_accounts(rewritten["accounts"]))
    return lines


def _format_execution_summary(execution):
    summary = execution["summary"]
    return (
        "rows=%d read=%d filtered=%d join_output=%d groups=%d"
        % (
            execution["row_count"],
            summary["rows_read"],
            summary["filtered_rows"],
            summary["join_output_rows"],
            summary["aggregate_groups"],
        )
    )


def _render_accounts(accounts):
    result = []
    for account in accounts:
        result.append(
            "    path=%s kind=%s invocations=%d read=%d in=%d out=%d filtered=%d join_out=%d groups=%d"
            % (
                account["path"],
                account["kind"],
                account["invocations"],
                account["rows_read"],
                account["rows_in"],
                account["rows_out"],
                account["filtered_rows"],
                account["join_output"],
                account["group_count"],
            )
        )
    return result


def _indent(text, prefix):
    return [prefix + line for line in str(text).splitlines()]


def _one_line(text):
    return str(text).replace("\n", " | ")

