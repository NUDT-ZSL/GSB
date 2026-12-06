"""Deterministic test selection and skip-evidence construction."""

from __future__ import annotations

from typing import Any

from .errors import InputValidationError


def coverage_points(test: dict[str, Any]) -> list[dict[str, str | None]]:
    points: list[dict[str, str | None]] = []
    if isinstance(test.get("covers"), list):
        for item in test["covers"]:
            if isinstance(item, str):
                points.append({"target_id": item, "unit": None})
            elif isinstance(item, dict) and item.get("target"):
                points.append({"target_id": str(item["target"]), "unit": item.get("unit")})
            else:
                raise InputValidationError(f"test {test.get('test_id')} has invalid coverage entry")
    else:
        targets = test.get("covers_targets", [])
        units_by_target = test.get("covers_units", {})
        for target in targets:
            units = units_by_target.get(target) if isinstance(units_by_target, dict) else None
            if units:
                for unit in units:
                    points.append({"target_id": str(target), "unit": str(unit)})
            else:
                points.append({"target_id": str(target), "unit": None})
    unique: dict[tuple[str, str | None], dict[str, str | None]] = {}
    for point in points:
        unique[(str(point["target_id"]), point.get("unit"))] = point
    return list(unique.values())


def _passed_evidence(evidence_by_test: dict[str, list[dict[str, Any]]], test_id: str) -> list[dict[str, Any]]:
    records = [
        record for record in evidence_by_test.get(test_id, [])
        if record.get("status") in {"passed", "PASSED", "success"}
    ]
    return sorted(records, key=lambda item: (int(item.get("round", 0)), str(item.get("evidence_id", ""))))


def _unit_decision(target_decision: dict[str, Any], unit: str | None) -> dict[str, Any] | None:
    if unit is None:
        return None
    for item in target_decision.get("unit_decisions", []):
        if item.get("unit") == unit:
            return item
    return None


def _point_is_risk(point: dict[str, str | None], target_decision: dict[str, Any]) -> bool:
    verdict = target_decision.get("verdict")
    if verdict == "reuse":
        return False
    unit_decision = _unit_decision(target_decision, point.get("unit"))
    if point.get("unit") is not None:
        return bool(unit_decision and unit_decision.get("verdict") == "rebuild")
    return verdict in {"rebuild", "partial_rebuild"}


def select_tests(
    test_catalog: dict[str, Any],
    evidence_doc: dict[str, Any],
    budget: dict[str, Any],
    affected_target_ids: list[str],
    target_decisions: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    tests = test_catalog.get("tests", [])
    evidence_by_test: dict[str, list[dict[str, Any]]] = {}
    for record in evidence_doc.get("evidence", []):
        evidence_by_test.setdefault(str(record.get("test_id")), []).append(record)

    budget_total = int(budget.get("total_ms", 0))
    per_test_timeout = budget.get("per_test_timeout_ms")
    if budget_total <= 0:
        raise InputValidationError("timeout_budget.total_ms must be positive")

    affected_set = set(affected_target_ids)
    parsed_tests: list[dict[str, Any]] = []
    for test in tests:
        test_id = str(test["test_id"])
        points = coverage_points(test)
        affected_points = [point for point in points if point["target_id"] in affected_set]
        parsed_tests.append(
            {
                "test": test,
                "test_id": test_id,
                "points": points,
                "affected_points": affected_points,
                "duration_ms": int(test.get("duration_ms", evidence_by_test.get(test_id, [{}])[-1].get("duration_ms", 0))),
                "evidence": _passed_evidence(evidence_by_test, test_id),
            }
        )

    selected_ids: set[str] = set()
    selection_reasons: dict[str, list[str]] = {}

    def force(test_id: str, reason: str) -> None:
        selected_ids.add(test_id)
        selection_reasons.setdefault(test_id, [])
        if reason not in selection_reasons[test_id]:
            selection_reasons[test_id].append(reason)

    for item in parsed_tests:
        test = item["test"]
        if not item["affected_points"]:
            continue
        if test.get("force_run") or test.get("criticality") == "regression_guard":
            force(item["test_id"], "mandatory_regression_guard")
        risk_points = [p for p in item["affected_points"] if _point_is_risk(p, target_decisions[p["target_id"]])]
        if risk_points:
            force(item["test_id"], "covers_rebuild_or_partial_scope")
        if not item["evidence"] and test.get("allow_evidence_skip", True):
            force(item["test_id"], "missing_historical_pass_evidence")

    # Candidate eligibility is evaluated before writing skip records; candidates
    # without a reuse/coverage guarantee are promoted to the running set.
    skip_candidates: list[dict[str, Any]] = []
    for item in parsed_tests:
        if not item["affected_points"] or item["test_id"] in selected_ids:
            continue
        if not item["evidence"]:
            force(item["test_id"], "missing_historical_pass_evidence")
            continue
        skip_candidates.append(item)

    hard_target_coverage: dict[str, list[str]] = {}
    for item in parsed_tests:
        if item["test_id"] not in selected_ids:
            continue
        for point in item["affected_points"]:
            hard_target_coverage.setdefault(str(point["target_id"]), []).append(item["test_id"])
    hard_target_coverage = {
        target_id: sorted(set(test_ids)) for target_id, test_ids in hard_target_coverage.items()
    }

    eligible_skips: list[tuple[dict[str, Any], list[dict[str, Any]], list[str]]] = []
    for item in sorted(skip_candidates, key=lambda x: x["test_id"]):
        guarantees: list[dict[str, Any]] = []
        eligible = True
        skip_reasons: list[str] = []
        for point in sorted(item["affected_points"], key=lambda p: (str(p["target_id"]), str(p.get("unit")))):
            target_id = str(point["target_id"])
            decision = target_decisions[target_id]
            reused_safe = bool(decision.get("reuse_safe")) and decision.get("verdict") == "reuse"
            covering_tests = [
                test_id for test_id in hard_target_coverage.get(target_id, [])
                if test_id != item["test_id"]
            ]
            if reused_safe:
                skip_reasons.append("target_cache_reuse_safe")
                evidence_for_key = [
                    record for record in item["evidence"]
                    if record.get("cache_key") == decision.get("cache_key")
                ]
                if not evidence_for_key:
                    eligible = False
                    break
            elif covering_tests:
                skip_reasons.append("covered_by_other_executing_tests")
            else:
                eligible = False
                break
            guarantees.append(
                {
                    "target_id": target_id,
                    "unit": point.get("unit"),
                    "target_verdict": decision.get("verdict"),
                    "target_cache_key": decision.get("cache_key"),
                    "reuse_safe": reused_safe,
                    "covered_by_executing_tests": covering_tests,
                    "matching_current_key_evidence": (
                        [
                            record.get("evidence_id")
                            for record in item["evidence"]
                            if record.get("cache_key") == decision.get("cache_key")
                        ]
                        if reused_safe else []
                    ),
                }
            )
        if eligible:
            eligible_skips.append((item, guarantees, sorted(set(skip_reasons))))
        else:
            force(item["test_id"], "uncovered_affected_target_without_reuse_safety")

    # Recompute final coverage after all conservative promotions.
    selected_target_coverage = {}
    selected_records: list[dict[str, Any]] = []
    selected_duration = 0
    for item in sorted(parsed_tests, key=lambda x: x["test_id"]):
        if item["test_id"] not in selected_ids:
            continue
        selected_duration += item["duration_ms"]
        for point in item["affected_points"]:
            selected_target_coverage.setdefault(str(point["target_id"]), []).append(item["test_id"])
        selected_records.append(
            {
                "test_id": item["test_id"],
                "test_name": item["test"].get("name", item["test_id"]),
                "suite": item["test"].get("suite"),
                "decision": "run",
                "reasons": selection_reasons.get(item["test_id"], []),
                "covered_points": item["affected_points"],
                "estimated_duration_ms": item["duration_ms"],
                "passed_evidence_count": len(item["evidence"]),
                "latest_evidence_id": item["evidence"][-1].get("evidence_id") if item["evidence"] else None,
            }
        )
    for target_id in selected_target_coverage:
        selected_target_coverage[target_id] = sorted(set(selected_target_coverage[target_id]))

    skipped_records: list[dict[str, Any]] = []
    for item, guarantees, skip_reasons in eligible_skips:
        final_guarantees: list[dict[str, Any]] = []
        final_reasons = set(skip_reasons)
        for guarantee in guarantees:
            target_id = guarantee["target_id"]
            covering_tests = [
                test_id for test_id in selected_target_coverage.get(target_id, [])
                if test_id != item["test_id"]
            ]
            if covering_tests:
                final_reasons.add("covered_by_other_executing_tests")
            guarantee["covered_by_executing_tests"] = covering_tests
            final_guarantees.append(guarantee)
        latest = item["evidence"][-1]
        skipped_records.append(
            {
                "test_id": item["test_id"],
                "test_name": item["test"].get("name", item["test_id"]),
                "suite": item["test"].get("suite"),
                "decision": "skipped",
                "skip_reason": "+".join(sorted(final_reasons)),
                "covered_points": item["affected_points"],
                "coverage_guarantees": final_guarantees,
                "evidence_chain": [
                    {
                        "evidence_id": record.get("evidence_id"),
                        "round": record.get("round"),
                        "status": record.get("status"),
                        "duration_ms": record.get("duration_ms"),
                        "cache_key": record.get("cache_key"),
                        "source": "test_evidence",
                    }
                    for record in item["evidence"][-3:]
                ],
                "latest_evidence_id": latest.get("evidence_id"),
                "historical_pass_round": latest.get("round"),
                "budget_margin": {
                    "budget_total_ms": budget_total,
                    "selected_planned_duration_ms": selected_duration,
                    "budget_remaining_ms": budget_total - selected_duration,
                    "skipped_test_historical_duration_ms": item["duration_ms"],
                    "per_test_timeout_ms": per_test_timeout,
                },
            }
        )

    out_of_scope = [
        {
            "test_id": item["test_id"],
            "test_name": item["test"].get("name", item["test_id"]),
            "decision": "out_of_scope",
            "reason": "covers_no_affected_target",
            "covered_targets": sorted({str(p["target_id"]) for p in item["points"]}),
        }
        for item in sorted(parsed_tests, key=lambda x: x["test_id"])
        if not item["affected_points"]
    ]

    affected_test_ids = {item["test_id"] for item in parsed_tests if item["affected_points"]}
    skipped_ids = {record["test_id"] for record in skipped_records}
    budget_ok = selected_duration <= budget_total
    per_test_violations = [
        record["test_id"] for record in selected_records
        if per_test_timeout and record["estimated_duration_ms"] > int(per_test_timeout)
    ]
    return {
        "budget": {
            "total_ms": budget_total,
            "per_test_timeout_ms": per_test_timeout,
            "selected_planned_duration_ms": selected_duration,
            "budget_remaining_ms": budget_total - selected_duration,
            "budget_status": "ok" if budget_ok and not per_test_violations else "violated",
            "per_test_timeout_violations": per_test_violations,
        },
        "selected_tests": selected_records,
        "skipped_tests": skipped_records,
        "out_of_scope_tests": out_of_scope,
        "coverage_by_target": {
            target_id: selected_target_coverage.get(target_id, [])
            for target_id in sorted(affected_target_ids)
        },
        "totals": {
            "catalog_test_count": len(tests),
            "affected_test_count": len(affected_test_ids),
            "run_count": len(selected_records),
            "skipped_count": len(skipped_records),
            "out_of_scope_count": len(out_of_scope),
            "selected_duration_ms": selected_duration,
            "skipped_historical_duration_ms": sum(r["budget_margin"]["skipped_test_historical_duration_ms"]
                                                for r in skipped_records),
            "time_saved_ms": sum(r["budget_margin"]["skipped_test_historical_duration_ms"]
                                  for r in skipped_records),
        },
    }
