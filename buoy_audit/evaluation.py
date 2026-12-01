"""Precision/recall and mismatch reporting against manual labels."""

from __future__ import annotations

from typing import Any

from .models import VERDICTS, VERDICT_LABELS


def evaluate_verdicts(
    results: list[dict[str, Any]],
    annotations: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    confusion = {
        expected: {predicted: 0 for predicted in VERDICTS}
        for expected in VERDICTS
    }
    mismatches: list[dict[str, Any]] = []
    compared = 0
    missing_annotations: list[str] = []

    for result in results:
        sentence_id = result["sentence_id"]
        annotation = annotations.get(sentence_id)
        if annotation is None:
            missing_annotations.append(sentence_id)
            continue
        expected = annotation["label"]
        predicted = result["verdict"]
        if expected not in confusion:
            continue
        confusion[expected][predicted] += 1
        compared += 1
        if expected != predicted:
            mismatches.append(
                {
                    "sentence_id": sentence_id,
                    "text": result["text"],
                    "expected": expected,
                    "predicted": predicted,
                    "confidence": result["confidence"],
                    "reason": result["reason"],
                    "annotation_reason": annotation.get("reason", ""),
                }
            )

    per_class: dict[str, dict[str, float | int]] = {}
    for label in VERDICTS:
        true_positive = confusion[label][label]
        predicted_positive = sum(
            confusion[expected][label] for expected in VERDICTS
        )
        actual_positive = sum(confusion[label].values())
        precision = (
            true_positive / predicted_positive if predicted_positive else 0.0
        )
        recall = true_positive / actual_positive if actual_positive else 0.0
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )
        per_class[label] = {
            "label": VERDICT_LABELS[label],
            "support": actual_positive,
            "predicted": predicted_positive,
            "true_positive": true_positive,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
        }

    accuracy = (
        sum(confusion[label][label] for label in VERDICTS) / compared
        if compared
        else 0.0
    )
    macro_precision = sum(
        float(per_class[label]["precision"]) for label in VERDICTS
    ) / len(VERDICTS)
    macro_recall = sum(
        float(per_class[label]["recall"]) for label in VERDICTS
    ) / len(VERDICTS)

    return {
        "annotated_sentences": compared,
        "accuracy": round(accuracy, 4),
        "macro_precision": round(macro_precision, 4),
        "macro_recall": round(macro_recall, 4),
        "per_class": per_class,
        "confusion_matrix": confusion,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "missing_annotations": missing_annotations,
    }


def audit_statement_truth(
    sentences: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare extracted structure with each generated sentence's truth."""
    audits: list[dict[str, Any]] = []
    mismatch_count = 0
    for sentence in sentences:
        expected = sentence.get("truth", {}).get("claims", [])
        actual = sentence.get("statements", [])
        expected_norm = [
            {
                "channel": claim.get("channel"),
                "direction": claim.get("direction"),
                "magnitude": claim.get("magnitude", "none"),
                "negated": bool(claim.get("negated", False)),
                "sustained": bool(claim.get("sustained", False)),
            }
            for claim in expected
        ]
        actual_norm = [
            {
                "channel": statement.get("channel"),
                "direction": statement.get("direction"),
                "magnitude": statement.get("magnitude", "none"),
                "negated": bool(statement.get("negated", False)),
                "sustained": bool(statement.get("sustained", False)),
            }
            for statement in actual
        ]
        mismatches: list[dict[str, Any]] = []
        unmatched_actual = list(actual_norm)
        for truth in expected_norm:
            if truth in unmatched_actual:
                unmatched_actual.remove(truth)
            else:
                mismatches.append(
                    {"expected_claim": truth, "problem": "未抽取到完全一致的陈述"}
                )
        for extra in unmatched_actual:
            mismatches.append(
                {"actual_claim": extra, "problem": "抽取到真值之外的陈述"}
            )
        status = "matched" if not mismatches else "mismatch"
        if mismatches:
            mismatch_count += 1
        audits.append(
            {
                "sentence_id": sentence.get("sentence_id"),
                "status": status,
                "expected": expected_norm,
                "actual": actual_norm,
                "mismatches": mismatches,
            }
        )
    return {
        "sentences_checked": len(audits),
        "mismatch_count": mismatch_count,
        "audits": audits,
    }
