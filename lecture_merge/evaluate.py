"""Independent annotation checks and signature cross-validation."""

from __future__ import annotations

from itertools import combinations
from typing import Any

from .data import Dataset
from .merge import CandidatePair, MergeResult


_VARIANT_ALIASES = {
    "replace": "replacement",
    "replacement": "replacement",
    "substitute": "replacement",
    "changed": "replacement",
    "add": "addition",
    "addition": "addition",
    "insert": "addition",
    "inserted": "addition",
    "conflict": "conflict",
    "contradiction": "conflict",
    "inconsistent": "conflict",
    "none": "none",
    "same": "none",
    "unchanged": "none",
    "duplicate": "none",
}


def _normalize_variant(value: str) -> str:
    return _VARIANT_ALIASES.get(value.lower(), value.lower())


def _co_group_f1(expected_groups: list[list[str]], actual_groups: list[list[str]]) -> dict[str, Any]:
    paragraph_ids = {
        paragraph_id for group in expected_groups for paragraph_id in group
    } | {
        paragraph_id for group in actual_groups for paragraph_id in group
    }
    expected_pairs = {
        frozenset(pair)
        for group in expected_groups
        for pair in combinations(group, 2)
    }
    actual_pairs = {
        frozenset(pair)
        for group in actual_groups
        for pair in combinations(group, 2)
    }
    true_positive = len(expected_pairs & actual_pairs)
    precision = true_positive / len(actual_pairs) if actual_pairs else 1.0
    recall = true_positive / len(expected_pairs) if expected_pairs else 1.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall else 0.0
    )
    false_merges = sorted(
        [sorted(pair) for pair in actual_pairs - expected_pairs]
    )
    missed_groups = sorted(
        [sorted(pair) for pair in expected_pairs - actual_pairs]
    )
    exact_matches = 0
    for expected in expected_groups:
        if any(set(expected) == set(actual) for actual in actual_groups):
            exact_matches += 1
    return {
        "paragraph_count": len(paragraph_ids),
        "expected_group_count": len(expected_groups),
        "actual_group_count": len(actual_groups),
        "pair_precision": round(precision, 6),
        "pair_recall": round(recall, 6),
        "pair_f1": round(f1, 6),
        "exact_group_matches": exact_matches,
        "exact_group_accuracy": round(
            exact_matches / len(expected_groups) if expected_groups else 1.0, 6
        ),
        "false_merge_pairs": false_merges[:30],
        "missed_group_pairs": missed_groups[:30],
    }


def _actual_variant(
    correspondence: Any,
    group_of_paragraph: dict[str, str],
    group_by_id: dict[str, Any],
    pair_lookup: dict[frozenset[str], CandidatePair],
) -> tuple[str, dict[str, Any]]:
    expected = _normalize_variant(correspondence.variant)
    if correspondence.right is None:
        group = group_by_id.get(group_of_paragraph.get(correspondence.left, ""))
        actual = group.difference_type if group else "unassigned"
        return actual, {"mode": "addition_without_right_paragraph"}
    left_group_id = group_of_paragraph.get(correspondence.left)
    right_group_id = group_of_paragraph.get(correspondence.right)
    if left_group_id and left_group_id == right_group_id:
        group = group_by_id[left_group_id]
        return group.difference_type, {
            "mode": "same_group",
            "group_id": left_group_id,
            "group_reasons": group.reasons,
        }
    pair = pair_lookup.get(frozenset((correspondence.left, correspondence.right)))
    if pair and pair.comparison.conflict:
        return "conflict", {
            "mode": "separate_conflict_groups",
            "reasons": pair.comparison.conflict_reasons,
        }
    left_group = group_by_id.get(left_group_id or "")
    right_group = group_by_id.get(right_group_id or "")
    if (
        right_group
        and right_group.difference_type == "addition"
        and right_group_id != left_group_id
    ):
        return "addition", {
            "mode": "separate_addition_group",
            "right_group": right_group_id,
        }
    return "separate", {
        "mode": "separate_groups",
        "left_group": left_group_id,
        "right_group": right_group_id,
        "expected": expected,
    }


def _variation_metrics(
    annotation: Any,
    merge_result: MergeResult,
) -> dict[str, Any]:
    group_of_paragraph = {
        member.paragraph_id: group.group_id
        for group in merge_result.groups for member in group.members
    }
    group_by_id = {group.group_id: group for group in merge_result.groups}
    pair_lookup = {pair.key: pair for pair in merge_result.candidates}
    checks: list[dict[str, Any]] = []
    correct = 0
    counted = 0
    for correspondence in annotation.correspondences:
        expected = _normalize_variant(correspondence.variant)
        if expected not in {"replacement", "addition", "conflict"}:
            continue
        actual, detail = _actual_variant(
            correspondence, group_of_paragraph, group_by_id, pair_lookup
        )
        passed = actual == expected
        correct += int(passed)
        counted += 1
        checks.append({
            "left": correspondence.left,
            "right": correspondence.right,
            "expected": expected,
            "actual": actual,
            "passed": passed,
            "note": correspondence.note,
            "detail": detail,
        })
    return {
        "count": counted,
        "correct": correct,
        "accuracy": round(correct / counted if counted else 1.0, 6),
        "checks": checks,
    }


def _signature_consistency(merge_result: MergeResult) -> dict[str, Any]:
    formulas = [
        formula
        for member in merge_result.lecture.paragraphs()
        for formula in member.formulas
        if formula.result.parse_status != "empty"
    ]
    agreement = 0
    disagreement = 0
    examples: list[dict[str, Any]] = []
    for left, right in combinations(formulas, 2):
        primary_same = left.result.signature == right.result.signature
        independent_same = (
            left.result.independent_signature == right.result.independent_signature
        )
        if primary_same == independent_same:
            agreement += 1
        else:
            disagreement += 1
            if len(examples) < 20:
                examples.append({
                    "left": left.formula_id,
                    "right": right.formula_id,
                    "primary_same": primary_same,
                    "independent_same": independent_same,
                })
    total = agreement + disagreement
    return {
        "formula_count": len(formulas),
        "pair_count": total,
        "agreement": agreement,
        "disagreement": disagreement,
        "agreement_rate": round(agreement / total if total else 1.0, 6),
        "examples": examples,
    }


def evaluate_dataset(
    dataset: Dataset,
    merge_results: list[MergeResult],
) -> dict[str, Any]:
    annotations = dataset.annotation_by_lecture()
    results_by_lecture = {
        result.lecture.lecture_id: result for result in merge_results
    }
    checks: list[dict[str, Any]] = []
    signature_checks: list[dict[str, Any]] = []
    for lecture_id, annotation in annotations.items():
        result = results_by_lecture.get(lecture_id)
        if result is None:
            checks.append({
                "lecture_id": lecture_id,
                "status": "missing_merge_result",
            })
            continue
        expected_groups = [
            list(group.get("paragraph_ids", []))
            for group in annotation.expected_groups
        ]
        actual_groups = [group.member_ids for group in result.groups]
        group_metrics = _co_group_f1(expected_groups, actual_groups)
        variation = _variation_metrics(annotation, result)
        checks.append({
            "lecture_id": lecture_id,
            "grouping": group_metrics,
            "variation": variation,
        })
        signature_checks.append({
            "lecture_id": lecture_id,
            **_signature_consistency(result),
        })
    return {
        "lecture_checks": checks,
        "signature_checks": signature_checks,
        "passed": all(
            check.get("grouping", {}).get("pair_f1", 0.0) >= 0.95
            and check.get("variation", {}).get("accuracy", 0.0) >= 0.95
            for check in checks
            if "grouping" in check
        ) and all(
            check["agreement_rate"] >= 0.99 for check in signature_checks
        ),
    }
