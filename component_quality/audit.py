from __future__ import annotations

import math
from typing import Any

import numpy as np


def _component_map(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(component["component_id"]): component
        for component in result.get("component_results", [])
    }


def _metric_difference(candidate: Any, reference: Any) -> float:
    if candidate is None or reference is None:
        return float("inf")
    if isinstance(reference, list):
        if not isinstance(candidate, list) or len(candidate) != len(reference):
            return float("inf")
        if not reference:
            return 0.0
        return float(
            np.max(
                np.abs(
                    np.asarray(candidate, dtype=np.float64)
                    - np.asarray(reference, dtype=np.float64)
                )
            )
        )
    if isinstance(reference, (int, float)):
        if not isinstance(candidate, (int, float)):
            return float("inf")
        return abs(float(candidate) - float(reference))
    return 0.0 if candidate == reference else float("inf")


def compare_inference(
    candidate: dict[str, Any],
    reference: dict[str, Any],
    *,
    tolerance: float = 1e-5,
    grade_agreement_min: float = 0.995,
) -> dict[str, Any]:
    candidate_map = _component_map(candidate)
    reference_map = _component_map(reference)
    ids = sorted(set(reference_map) | set(candidate_map))
    duplicate_candidate_ids = len(candidate_map) - len(
        {item["component_id"] for item in candidate.get("component_results", [])}
    )
    missing_candidate_ids = sorted(set(reference_map) - set(candidate_map))
    extra_candidate_ids = sorted(set(candidate_map) - set(reference_map))
    comparable = 0
    grade_matches = 0
    maximum = 0.0
    exceeding: list[dict[str, Any]] = []
    attribution_errors: list[dict[str, Any]] = []
    position_mismatches: list[dict[str, Any]] = []
    nonfinite: list[str] = []

    for component_id in ids:
        candidate_item = candidate_map.get(component_id)
        reference_item = reference_map.get(component_id)
        if candidate_item is None or reference_item is None:
            continue
        if candidate_item.get("position_key") != reference_item.get("position_key"):
            attribution_errors.append(
                {
                    "component_id": component_id,
                    "candidate_position": candidate_item.get("position"),
                    "reference_position": reference_item.get("position"),
                }
            )
        if candidate_item.get("status") != "trusted":
            continue
        comparable += 1
        reference_grade = reference_item.get("grade")
        if candidate_item.get("grade") == reference_grade:
            grade_matches += 1
        else:
            position_mismatches.append(
                {
                    "component_id": component_id,
                    "candidate_grade": candidate_item.get("grade"),
                    "reference_grade": reference_grade,
                }
            )
        metrics = {
            "valid_position_count": reference_item.get("valid_position_count"),
            "weighted_measurement": reference_item.get("weighted_measurement"),
            "weighted_abs_measurement": reference_item.get("weighted_abs_measurement"),
            "weighted_score": reference_item.get("weighted_score"),
            "weighted_contribution_sum": reference_item.get("weighted_contribution_sum"),
        }
        for metric_name, expected in metrics.items():
            actual = candidate_item.get(metric_name)
            difference = _metric_difference(actual, expected)
            if math.isinf(difference):
                if actual is None:
                    nonfinite.append(f"{component_id}:{metric_name}:missing")
                else:
                    nonfinite.append(f"{component_id}:{metric_name}:nonfinite")
            maximum = max(maximum, difference)
            if difference > tolerance:
                exceeding.append(
                    {
                        "component_id": component_id,
                        "metric": metric_name,
                        "max_abs_difference": difference,
                    }
                )

    grade_agreement = (
        float(grade_matches) / float(comparable) if comparable else 1.0
    )
    ledger_unique = int(candidate.get("ledger", {}).get("unique_component_count", 0))
    verdicts = candidate.get("verdict_counts", {})
    verdict_total = int(sum(int(value) for value in verdicts.values()))
    return {
        "component_count_reference": len(reference_map),
        "component_count_candidate": len(candidate_map),
        "duplicate_candidate_ids": duplicate_candidate_ids,
        "missing_candidate_ids": missing_candidate_ids,
        "extra_candidate_ids": extra_candidate_ids,
        "comparable_trusted_count": comparable,
        "max_abs_difference": maximum,
        "within_tolerance": len(exceeding) == 0 and not nonfinite,
        "tolerance": tolerance,
        "exceeding_components": exceeding,
        "nonfinite_metrics": nonfinite,
        "attribution_error_count": len(attribution_errors),
        "attribution_errors": attribution_errors,
        "grade_matches": grade_matches,
        "grade_mismatch_count": comparable - grade_matches,
        "grade_agreement": grade_agreement,
        "grade_agreement_min": grade_agreement_min,
        "grade_agreement_ok": grade_agreement >= grade_agreement_min,
        "grade_mismatches": position_mismatches,
        "verdict_counts": verdicts,
        "verdict_total": verdict_total,
        "verdict_total_matches_unique": verdict_total == ledger_unique,
        "trusted_plus_untrusted_matches_unique": (
            int(candidate.get("trusted_component_count", 0))
            + int(candidate.get("untrusted_component_count", 0))
            == ledger_unique
        ),
        "ok": (
            duplicate_candidate_ids == 0
            and not missing_candidate_ids
            and not extra_candidate_ids
            and not exceeding
            and not nonfinite
            and not attribution_errors
            and verdict_total == ledger_unique
            and grade_agreement >= grade_agreement_min
        ),
    }


def assert_component_accounting(result: dict[str, Any]) -> None:
    ids = [item["component_id"] for item in result["component_results"]]
    if len(ids) != len(set(ids)):
        raise AssertionError("component result IDs are not unique")
    if len(set(ids)) != result["ledger"]["unique_component_count"]:
        raise AssertionError("component result count differs from unique ledger count")
    if sum(result["verdict_counts"].values()) != result["ledger"]["unique_component_count"]:
        raise AssertionError("verdict totals differ from unique ledger count")


__all__ = ["assert_component_accounting", "compare_inference"]
