"""Positive and confusion-aware negative pair construction."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any


CONFUSION_TYPES = ("same_place_diff_person", "same_person_diff_event")


def _candidate_negatives(
    paragraph: dict[str, Any],
    all_events: list[dict[str, Any]],
) -> dict[str, str | None]:
    related = set(paragraph["related_entry_ids"])
    pseudo = set(paragraph["generator_pseudo_negative_entry_ids"])
    same_place: list[dict[str, Any]] = []
    same_person: list[dict[str, Any]] = []
    for event in all_events:
        if event["entry_id"] in related or event["entry_id"] in pseudo:
            continue
        if event["event_id"] == paragraph["event_id"]:
            continue
        if (
            event["place_id"] == paragraph["place_id"]
            and event["person_id"] != paragraph["person_id"]
        ):
            same_place.append(event)
        if (
            event["person_id"] == paragraph["person_id"]
            and event["event_id"] != paragraph["event_id"]
        ):
            same_person.append(event)
    # Stable list order follows the generated catalogue order.
    same_place.sort(key=lambda row: row["entry_id"])
    same_person.sort(key=lambda row: row["entry_id"])
    return {
        "same_place_diff_person": same_place[0]["entry_id"] if same_place else None,
        "same_person_diff_event": same_person[0]["entry_id"] if same_person else None,
    }


def build_pairs(
    paragraphs: list[dict[str, Any]],
    entries: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Create all associated positives plus two required negative families."""

    event_entries = [row for row in entries if row["entry_type"] == "event" and not row.get("generator_pseudo_negative", False)]
    event_by_id = {row["entry_id"]: row for row in event_entries}
    pair_rows: list[dict[str, Any]] = []
    counter: Counter[str] = Counter()
    split_counts: dict[str, Counter[str]] = defaultdict(Counter)
    missing: list[str] = []

    for paragraph in paragraphs:
        split = paragraph["split"]
        for related_id in paragraph["related_entry_ids"]:
            pair_rows.append(
                {
                    "pair_id": f"PAIR-{len(pair_rows) + 1:06d}",
                    "paragraph_id": paragraph["paragraph_id"],
                    "entry_id": related_id,
                    "source_paragraph_id": paragraph["paragraph_id"],
                    "source_entry_id": related_id,
                    "relation": "positive",
                    "confusion_type": "positive",
                    "usable_for_training": split == "train",
                    "split": split,
                }
            )
            counter["positive"] += 1
            split_counts[split]["positive"] += 1

        candidates = _candidate_negatives(paragraph, event_entries)
        for confusion_type in CONFUSION_TYPES:
            negative_id = candidates[confusion_type]
            if negative_id is None:
                missing.append(f"{paragraph['paragraph_id']}:{confusion_type}")
                continue
            pair_rows.append(
                {
                    "pair_id": f"PAIR-{len(pair_rows) + 1:06d}",
                    "paragraph_id": paragraph["paragraph_id"],
                    "entry_id": negative_id,
                    "source_paragraph_id": paragraph["paragraph_id"],
                    "source_entry_id": negative_id,
                    "relation": "negative",
                    "confusion_type": confusion_type,
                    "usable_for_training": split == "train",
                    "split": split,
                    "negative_entry_type": event_by_id[negative_id]["entry_type"],
                }
            )
            counter[confusion_type] += 1
            split_counts[split][confusion_type] += 1

    summary = {
        "pair_counts": dict(sorted(counter.items())),
        "pair_counts_by_split": {
            split: dict(sorted(counts.items()))
            for split, counts in sorted(split_counts.items())
        },
        "negative_construction_rules": {
            "same_place_diff_person": (
                "candidate event has the anchor's place_id and a different person_id"
            ),
            "same_person_diff_event": (
                "candidate event has the anchor's person_id and a different event_id"
            ),
        },
        "pseudo_negative_policy": (
            "generator-marked duplicate event entries are excluded from pairs; "
            "their entries remain in the catalogue for the similarity-threshold audit"
        ),
        "missing_negative_pairs": missing,
        "total_pairs": len(pair_rows),
        "positive_pairs": counter["positive"],
        "negative_pairs": sum(counter[key] for key in CONFUSION_TYPES),
    }
    return pair_rows, summary

