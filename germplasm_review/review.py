from __future__ import annotations

from collections import defaultdict
from typing import Any

from .config import Catalog
from .hierarchy import HierarchyData, merge_hierarchy


def _descendants(catalog: Catalog, hierarchy: HierarchyData) -> dict[str, set[str]]:
    merged = merge_hierarchy(catalog, hierarchy)
    children: dict[str, set[str]] = defaultdict(set)
    for relation in merged.relations:
        children[relation.parent].add(relation.child)
    result = {}
    for label in catalog.known_labels:
        pending = [label]
        collected: set[str] = set()
        while pending:
            current = pending.pop()
            if current in collected:
                continue
            collected.add(current)
            pending.extend(children.get(current, ()))
        result[label] = collected
    return result


def _related_labels(label: str, catalog: Catalog, descendants: dict[str, set[str]]) -> set[str]:
    related = {label}
    related.update(descendants.get(label, set()))
    entry = catalog.term_by_canonical.get(label)
    if entry:
        related.update(entry.aliases)
    return related


def _evidence_for_label(
    text: str,
    label: str,
    tokens: list[dict],
    catalog: Catalog,
    descendants: dict[str, set[str]],
) -> list[dict]:
    related = _related_labels(label, catalog, descendants)
    evidence: list[dict] = []
    seen_spans: set[tuple[int, int]] = set()

    for token in tokens:
        token_canonicals = set(token.get("canonical_terms", []))
        if token.get("normalized"):
            token_canonicals.add(token["normalized"])
        if not token_canonicals.intersection(related):
            continue
        span = int(token["start"]), int(token["end"])
        if span in seen_spans or span[0] >= span[1]:
            continue
        source = text[span[0] : span[1]]
        if source != token.get("text"):
            continue
        seen_spans.add(span)
        evidence.append(
            {
                "text": source,
                "start": span[0],
                "end": span[1],
                "matched_term": token.get("normalized"),
                "match_type": "direct_term" if token.get("kind") in {"seed", "parent", "quality", "trait"} else "context_term",
                "verified_slice": True,
            }
        )
        if len(evidence) >= 3:
            break

    if evidence:
        return evidence

    fallback_tokens = [
        token
        for token in tokens
        if token.get("text")
        and not all(char.isspace() for char in token["text"])
        and token.get("pos") != "w"
    ]
    if fallback_tokens:
        token = fallback_tokens[0]
        for candidate in fallback_tokens:
            if candidate.get("kind") in {"seed", "parent", "quality", "trait"}:
                token = candidate
                break
        start, end = int(token["start"]), int(token["end"])
        source = text[start:end]
        if source == token.get("text"):
            return [
                {
                    "text": source,
                    "start": start,
                    "end": end,
                    "matched_term": token.get("normalized"),
                    "match_type": "fallback_application_context",
                    "verified_slice": True,
                }
            ]
    return []


def build_review_items(
    application: dict[str, Any],
    probabilities: dict[str, float],
    predicted_labels: list[str],
    confidence_threshold: float,
    candidate_floor: float,
    catalog: Catalog,
    hierarchy: HierarchyData,
    hierarchy_violations: list[dict] | None = None,
    max_candidates: int = 8,
) -> list[dict[str, Any]]:
    tokens = application["normalized_tokens"]
    text = application["text"]
    descendants = _descendants(catalog, hierarchy)

    all_low_confidence = [
        label
        for label, probability in probabilities.items()
        if probability < confidence_threshold
    ]
    all_low_confidence.sort(key=lambda label: (-probabilities[label], label))
    candidate_labels = [
        label
        for label, probability in probabilities.items()
        if candidate_floor <= probability < confidence_threshold
    ]
    candidate_labels.sort(key=lambda label: (-probabilities[label], label))
    if not candidate_labels and all_low_confidence:
        candidate_labels = all_low_confidence[:1]

    review_items: list[dict[str, Any]] = []
    for label in candidate_labels[:max_candidates]:
        evidence = _evidence_for_label(text, label, tokens, catalog, descendants)
        if not evidence:
            continue
        review_items.append(
            {
                "application_id": application["id"],
                "label": label,
                "probability": float(probabilities[label]),
                "confidence_threshold": confidence_threshold,
                "candidate_floor": candidate_floor,
                "currently_predicted": label in predicted_labels,
                "reason": "below_confidence_threshold",
                "evidence": evidence,
            }
        )

    if candidate_labels and not review_items:
        label = candidate_labels[0]
        fallback = _evidence_for_label(text, label, tokens, catalog, descendants)
        if fallback:
            review_items.append(
                {
                    "application_id": application["id"],
                    "label": label,
                    "probability": float(probabilities[label]),
                    "confidence_threshold": confidence_threshold,
                    "candidate_floor": candidate_floor,
                    "currently_predicted": label in predicted_labels,
                    "reason": "below_confidence_threshold",
                    "evidence": fallback,
                }
            )

    for violation in hierarchy_violations or []:
        if not violation.get("auto_corrected", True) and violation.get("type") == "missing_child":
            related = [
                label
                for label in probabilities
                if label in violation.get("labels", [])
            ]
            evidence: list[dict] = []
            for label in related:
                evidence.extend(_evidence_for_label(text, label, tokens, catalog, descendants))
                if evidence:
                    break
            review_items.append(
                {
                    "application_id": application["id"],
                    "label": violation.get("labels", [""])[0],
                    "probability": max((probabilities.get(label, 0.0) for label in related), default=0.0),
                    "confidence_threshold": confidence_threshold,
                    "candidate_floor": candidate_floor,
                    "currently_predicted": True,
                    "reason": "hierarchy_parent_without_child",
                    "rule_id": violation.get("rule_id"),
                    "violation": violation,
                    "evidence": evidence,
                }
            )
    return review_items
