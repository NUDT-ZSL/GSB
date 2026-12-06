"""Compact expected-value extraction and verification."""

from __future__ import annotations

from typing import Any

from .errors import HarborError
from .model import RulesConfig, Scenario
from .engine import compare_rules, simulate, Simulator


EXPECTED_FORMAT = "harbor-sim-expected-v1"


def extract_run_contract(run_data: dict[str, Any]) -> dict[str, Any]:
    turns: dict[str, dict[str, Any]] = {}
    for frame in run_data["frames"]:
        units: dict[str, Any] = {}
        for unit in frame["units"]:
            skills: dict[str, list[Any]] = {}
            for row in unit["skills"]:
                skills[row["skill"]] = [
                    row["available"],
                    row["remaining_cooldown"],
                    row["charges"],
                    row["pending_charges"],
                    row["charge_recovery"],
                ]
            units[unit["unit"]] = {
                "available_skills": unit["available_skills"],
                "skills": skills,
                "accepted": [item["skill"] for item in unit["accepted_releases"]],
                "rejected": [
                    [
                        item["skill"],
                        item["reason"],
                        item["rule_clause"],
                        item["contest_object"],
                        item["preempted_by"],
                    ]
                    for item in unit["rejected_requests"]
                ],
            }
        turns[str(frame["turn"])] = units
    return {
        "version_id": run_data["version_id"],
        "charge_recovery_policy": run_data["charge_recovery_policy"],
        "turns": turns,
    }


def extract_difference_contract(comparison: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in comparison["differences"]:
        rows.append(
            {
                "turn": row["turn"],
                "unit": row["unit"],
                "skill": row["skill"],
                "availability": row["availability"],
                "remaining_cooldown": row["remaining_cooldown"],
                "remaining_cooldown_delta": row["remaining_cooldown_delta"],
                "charges": row["charges"],
                "charges_delta": row["charges_delta"],
                "released": row["released"],
            }
        )
    return rows


def verify_expected(
    scenario: Scenario,
    rules_a: RulesConfig,
    rules_b: RulesConfig,
    expected: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(expected, dict):
        raise HarborError("E_EXPECTED", "expected data must be an object")
    if expected.get("format") != EXPECTED_FORMAT:
        raise HarborError(
            "E_EXPECTED",
            "expected data has an unsupported format",
            details={"format": expected.get("format")},
        )
    expected_versions = expected.get("versions")
    if not isinstance(expected_versions, dict):
        raise HarborError("E_EXPECTED", "expected.versions must be an object")
    checks: list[dict[str, Any]] = []

    for rules in (rules_a, rules_b):
        expected_version = expected_versions.get(rules.version_id)
        if not isinstance(expected_version, dict):
            raise HarborError(
                "E_EXPECTED",
                "expected values are missing a compared version",
                details={"version_id": rules.version_id},
            )
        actual = extract_run_contract(simulate(scenario, rules).data)
        failures = _diff_contract(expected_version, actual, path=rules.version_id)
        checks.append(
            {
                "check": f"expected_turns:{rules.version_id}",
                "ok": not failures,
                "failures": failures[:20],
                "failure_count": len(failures),
            }
        )

    comparison = compare_rules(scenario, rules_a, rules_b)
    actual_differences = extract_difference_contract(comparison)
    expected_differences = expected.get("differences", [])
    failure = _diff_contract(
        expected_differences,
        actual_differences,
        path="differences",
    )
    checks.append(
        {
            "check": "difference_table",
            "ok": not failure,
            "failures": failure[:20],
            "failure_count": len(failure),
        }
    )

    illegal = [
        {
            "version_id": rules.version_id,
            "turn": frame["turn"],
            "unit": unit["unit"],
            "skill": item["skill"],
            "reason": item["reason"],
            "rule_clause": item["rule_clause"],
        }
        for rules in (rules_a, rules_b)
        for frame in simulate(scenario, rules).data["frames"]
        for unit in frame["units"]
        for item in unit["rejected_requests"]
    ]
    expected_illegal = expected.get("illegal_requests")
    if expected_illegal is not None:
        failure = _diff_contract(
            expected_illegal,
            illegal,
            path="illegal_requests",
        )
        checks.append(
            {
                "check": "illegal_request_clauses",
                "ok": not failure,
                "failures": failure[:20],
                "failure_count": len(failure),
            }
        )

    snapshot_turns = expected.get("snapshot_turns", [])
    if not isinstance(snapshot_turns, list):
        raise HarborError("E_EXPECTED", "expected.snapshot_turns must be an array")
    for rules in (rules_a, rules_b):
        full_run = simulate(scenario, rules)
        for snapshot_turn in snapshot_turns:
            snapshot = full_run.snapshot(snapshot_turn)
            resumed = Simulator(scenario, rules).resume(snapshot)
            expected_slice = [
                frame
                for frame in full_run.data["frames"]
                if frame["turn"] > snapshot_turn
            ]
            mismatch = _diff_contract(
                expected_slice,
                resumed.data["frames"],
                path=f"{rules.version_id}:resume:{snapshot_turn}",
            )
            checks.append(
                {
                    "check": f"snapshot_resume:{rules.version_id}:{snapshot_turn}",
                    "ok": not mismatch,
                    "failures": mismatch[:20],
                    "failure_count": len(mismatch),
                }
            )

    other_rules = rules_b if rules_a.version_id != rules_b.version_id else rules_a
    snapshot = simulate(scenario, rules_a).snapshot(
        min(spec.turn for spec in scenario.turns)
    )
    try:
        Simulator(scenario, other_rules).resume(snapshot)
        version_guard_ok = False
        version_guard_detail: dict[str, Any] = {}
    except HarborError as exc:
        version_guard_ok = exc.code == "E_SNAPSHOT"
        version_guard_detail = exc.to_dict()
    checks.append(
        {
            "check": "snapshot_version_guard",
            "ok": version_guard_ok,
            "details": version_guard_detail,
        }
    )

    passed = all(item["ok"] for item in checks)
    return {
        "ok": passed,
        "checks": checks,
        "summary": {
            "passed": sum(1 for item in checks if item["ok"]),
            "total": len(checks),
        },
    }


def _diff_contract(
    expected: Any,
    actual: Any,
    *,
    path: str,
) -> list[dict[str, Any]]:
    differences: list[dict[str, Any]] = []

    def walk(left: Any, right: Any, current: str) -> None:
        if len(differences) >= 50:
            return
        if type(left) is not type(right) and not (
            isinstance(left, (int, float))
            and isinstance(right, (int, float))
            and not isinstance(left, bool)
            and not isinstance(right, bool)
        ):
            differences.append(
                {
                    "path": current,
                    "expected": left,
                    "actual": right,
                }
            )
            return
        if isinstance(left, dict):
            for key in sorted(set(left) | set(right)):
                child = f"{current}.{key}"
                if key not in left:
                    differences.append(
                        {"path": child, "expected": "<missing>", "actual": right[key]}
                    )
                elif key not in right:
                    differences.append(
                        {"path": child, "expected": left[key], "actual": "<missing>"}
                    )
                else:
                    walk(left[key], right[key], child)
            return
        if isinstance(left, list):
            if len(left) != len(right):
                differences.append(
                    {
                        "path": current,
                        "expected": f"length={len(left)}",
                        "actual": f"length={len(right)}",
                    }
                )
            for index in range(min(len(left), len(right))):
                walk(left[index], right[index], f"{current}[{index}]")
            return
        if left != right:
            differences.append(
                {
                    "path": current,
                    "expected": left,
                    "actual": right,
                }
            )

    walk(expected, actual, path)
    return differences
