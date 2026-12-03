"""Acceptance checks against generator-embedded ground truth."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .errors import DataError
from .io_utils import load_rankings


def load_truth(config: dict[str, Any]) -> dict[str, Any]:
    path = Path(config["input"]["truth"])
    if not path.exists():
        raise DataError(f"真值文件不存在，无法执行验收: {path}")
    try:
        truth = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DataError(f"真值文件不是合法 JSON: {exc}") from exc
    if not isinstance(truth, dict) or not isinstance(truth.get("pairs"), list):
        raise DataError("真值文件缺少 pairs 数组")
    return truth


def run_acceptance(
    config: dict[str, Any],
    first_result: dict[str, Any],
    second_result: dict[str, Any],
    truth: dict[str, Any],
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    check = first_result["report"]["metric_self_check"]
    checks.append(
        {
            "name": "reference_metrics_match",
            "passed": bool(
                check["within_tolerance"] and check["mismatch_count"] == 0
            ),
            "details": {
                "comparisons": check["comparisons"],
                "mismatch_count": check["mismatch_count"],
                "max_abs_diff": check["max_abs_diff"],
                "tolerance": check["tolerance"],
            },
        }
    )

    report_equal = first_result["report"] == second_result["report"]
    indices_equal = _indices_equal(
        first_result["bootstrap_indices"], second_result["bootstrap_indices"]
    )
    checks.append(
        {
            "name": "deterministic_rerun",
            "passed": bool(report_equal and indices_equal),
            "details": {
                "report_equal": report_equal,
                "indices_equal": indices_equal,
                "first_report_fingerprint": _sha256_json(first_result["report"]),
                "second_report_fingerprint": _sha256_json(second_result["report"]),
            },
        }
    )

    rankings, _ = load_rankings(config["input"]["rankings"])
    for pair in truth["pairs"]:
        pair_name = str(pair.get("pair_id", "unnamed"))
        strategy_a = str(pair["strategy_a"])
        strategy_b = str(pair["strategy_b"])
        changed_actual = sorted(
            query_id
            for query_id in rankings.get(strategy_a, {})
            if rankings[strategy_a].get(query_id)
            != rankings.get(strategy_b, {}).get(query_id)
        )
        changed_expected = sorted(pair.get("changed_query_ids", []))
        checks.append(
            {
                "name": f"{pair_name}:changed_rankings",
                "passed": changed_actual == changed_expected,
                "details": {
                    "expected": changed_expected,
                    "actual": changed_actual,
                },
            }
        )

        comparisons = first_result["report"]["pairwise"]["comparisons"]
        for metric in pair.get("metrics", []):
            comparison = _find_comparison(
                comparisons,
                pair.get("scope", "overall"),
                pair.get("layer_id"),
                metric,
                strategy_a,
                strategy_b,
            )
            if comparison is None:
                checks.append(
                    {
                        "name": f"{pair_name}:{metric}",
                        "passed": False,
                        "details": {"reason": "comparison_not_found"},
                    }
                )
                continue
            oriented = _orient_comparison(comparison, strategy_a, strategy_b)
            expected = str(pair["expected_decision"])
            checks.append(
                {
                    "name": f"{pair_name}:{metric}",
                    "passed": oriented["decision"] == expected,
                    "details": {
                        "expected_decision": expected,
                        "actual_decision": oriented["decision"],
                        "strategy_a": strategy_a,
                        "strategy_b": strategy_b,
                        "observed_difference": oriented["observed_difference"],
                        "ci": [oriented["ci_lower"], oriented["ci_upper"]],
                        "p_value": oriented["p_value"],
                    },
                }
            )

    same_pair = next(
        (
            pair
            for pair in truth["pairs"]
            if pair.get("expected_decision") == "not_significant"
        ),
        None,
    )
    if same_pair is not None:
        leaked = []
        for row in first_result["report"]["pairwise"]["comparisons"]:
            left, right = row["strategy_a"], row["strategy_b"]
            if {left, right} == {same_pair["strategy_a"], same_pair["strategy_b"]}:
                if row["significant"]:
                    leaked.append(
                        {
                            "scope": row["scope"],
                            "layer_id": row["layer_id"],
                            "metric": row["metric"],
                            "p_value": row["p_value"],
                        }
                    )
        checks.append(
            {
                "name": "same_distribution_no_false_positive_any_scope",
                "passed": not leaked,
                "details": {"significant_comparisons": leaked},
            }
        )

    passed = all(check["passed"] for check in checks)
    return {
        "status": "pass" if passed else "fail",
        "error_code": None if passed else "E_ACCEPT",
        "seed": truth.get("seed"),
        "checks": checks,
        "failed_checks": [check for check in checks if not check["passed"]],
    }


def _find_comparison(
    comparisons: list[dict[str, Any]],
    scope: str,
    layer_id: str | None,
    metric: str,
    strategy_a: str,
    strategy_b: str,
) -> dict[str, Any] | None:
    for row in comparisons:
        if row["scope"] != scope or row["metric"] != metric:
            continue
        if scope == "layer" and row["layer_id"] != layer_id:
            continue
        if {row["strategy_a"], row["strategy_b"]} == {strategy_a, strategy_b}:
            return row
    return None


def _orient_comparison(
    row: dict[str, Any], strategy_a: str, strategy_b: str
) -> dict[str, Any]:
    if row["strategy_a"] == strategy_a and row["strategy_b"] == strategy_b:
        return dict(row)
    decision = row["decision"]
    flipped = {
        "significant_superior": "significant_inferior",
        "significant_inferior": "significant_superior",
        "not_significant": "not_significant",
    }[decision]
    return {
        **row,
        "strategy_a": strategy_a,
        "strategy_b": strategy_b,
        "observed_difference": -float(row["observed_difference"]),
        "bootstrap_mean_difference": -float(row["bootstrap_mean_difference"]),
        "ci_lower": -float(row["ci_upper"]),
        "ci_upper": -float(row["ci_lower"]),
        "decision": flipped,
    }


def _indices_equal(first: dict[str, np.ndarray], second: dict[str, np.ndarray]) -> bool:
    if set(first) != set(second):
        return False
    return all(np.array_equal(first[key], second[key]) for key in first)


def _sha256_json(payload: Any) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
