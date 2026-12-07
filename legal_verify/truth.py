"""Cross-check adjudicated results against truth embedded in samples."""

from __future__ import annotations

from typing import Any

from .engine import verdict_by_citation
from .loader import SampleSet


def _norm(value: Any) -> Any:
    return value if value is not None else None


def evaluate_truth(sample: SampleSet, result: dict[str, Any]) -> dict[str, Any]:
    verdicts = verdict_by_citation(result)
    checks: list[dict[str, Any]] = []
    passed_all = True
    for citation in sample.citations:
        cid = str(citation["citation_id"])
        verdict = verdicts.get(cid)
        field_checks: dict[str, dict[str, Any]] = {}
        if verdict is None:
            checks.append({"citation_id": cid, "passed": False, "fields": {"missing_verdict": {"ok": False}}})
            passed_all = False
            continue

        def compare(field: str, expected: Any, actual: Any) -> None:
            nonlocal passed_all
            ok = _norm(expected) == _norm(actual)
            field_checks[field] = {"expected": expected, "actual": actual, "ok": ok}
            if not ok:
                passed_all = False

        compare("expected_version", citation.get("expected_version"), verdict.get("adjudicated_version"))
        if "expected_chain_terminal_version" in citation:
            compare(
                "expected_chain_terminal_version",
                citation.get("expected_chain_terminal_version"),
                verdict.get("chain_terminal_version"),
            )
        compare("expected_consistency", citation.get("expected_consistency"), verdict.get("consistency"))
        expected_support = citation.get("expected_support")
        actual_support = (verdict.get("support") or {}).get("support_label")
        compare("expected_support", expected_support, actual_support)
        compare("expected_gap_cause", citation.get("expected_gap_cause"), verdict.get("gap_cause"))
        compare(
            "expected_first_break_record_id",
            citation.get("expected_first_break_record_id"),
            verdict.get("first_break_record_id"),
        )
        if "expected_interval_unconnectable" in citation:
            compare(
                "expected_interval_unconnectable",
                bool(citation.get("expected_interval_unconnectable")),
                bool(verdict.get("interval_unconnectable")),
            )
        if "expected_suggestion_kind" in citation:
            actual_kind = (verdict.get("suggestion") or {}).get("kind") if verdict.get("suggestion") else None
            compare("expected_suggestion_kind", citation.get("expected_suggestion_kind"), actual_kind)

        citation_passed = all(item["ok"] for item in field_checks.values())
        checks.append(
            {
                "citation_id": cid,
                "answer_id": citation.get("answer_id"),
                "passed": citation_passed,
                "fields": field_checks,
            }
        )

    expected_counts = sample.answers_payload.get("expected_gap_counts") or {}
    actual_counts = result["gap_diagnostics"]["counts"]
    count_checks = {}
    counts_passed = True
    for cause, expected_count in expected_counts.items():
        actual_count = int(actual_counts.get(cause, 0))
        ok = actual_count == int(expected_count)
        count_checks[cause] = {"expected": expected_count, "actual": actual_count, "ok": ok}
        counts_passed = counts_passed and ok
        if not ok:
            passed_all = False

    required_scenarios = sample.answers_payload.get("required_scenarios") or []
    scenario_checks = {}
    for tag in required_scenarios:
        covered = bool(result["scenario_coverage"].get(tag, {}).get("covered"))
        scenario_checks[tag] = {"covered": covered, "ok": covered}
        if not covered:
            passed_all = False

    passed_citations = sum(1 for item in checks if item["passed"])
    return {
        "schema": "legal-verify/truth-report/v1",
        "all_passed": passed_all and counts_passed,
        "citations_total": len(checks),
        "citations_passed": passed_citations,
        "gap_counts_check": count_checks,
        "scenario_check": scenario_checks,
        "checks": checks,
    }
