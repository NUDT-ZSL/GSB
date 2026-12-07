from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from .util import read_json


@dataclass(frozen=True)
class AliasEntry:
    alias: str
    canonical_id: str
    canonical_name: str
    specificity: int
    category: str


def load_alias_entries(skills_path: str) -> list[AliasEntry]:
    entries: list[AliasEntry] = []
    for skill in read_json(skills_path):
        for alias in skill["aliases"]:
            entries.append(
                AliasEntry(
                    alias=alias,
                    canonical_id=skill["canonical_id"],
                    canonical_name=skill["name"],
                    specificity=int(skill["specificity"]),
                    category=skill["category"],
                )
            )
    # Deduplicate identical aliases. If two canonical ids share an alias, the
    # more specific one wins here and both are still represented in extraction.
    unique: dict[tuple[str, str], AliasEntry] = {}
    for entry in entries:
        unique[(entry.alias, entry.canonical_id)] = entry
    return sorted(
        unique.values(),
        key=lambda entry: (-len(entry.alias), -entry.specificity, entry.alias, entry.canonical_id),
    )


def extract_skill_spans(
    text: str,
    record_id: int,
    record_type: str,
    entries: Iterable[AliasEntry],
    span_prefix: str,
) -> dict[str, Any]:
    entries = list(entries)
    candidates: list[dict[str, Any]] = []
    for start in range(len(text)):
        for entry in entries:
            if text.startswith(entry.alias, start):
                end = start + len(entry.alias)
                candidates.append(
                    {
                        "cid": len(candidates),
                        "start": start,
                        "end": end,
                        "length": end - start,
                        "alias": entry.alias,
                        "canonical_skill_id": entry.canonical_id,
                        "canonical_name": entry.canonical_name,
                        "specificity": entry.specificity,
                        "category": entry.category,
                    }
                )

    # Longest coverage first, then the more specific canonical identifier,
    # then left-most and canonical-id order for deterministic arbitration.
    candidates.sort(
        key=lambda row: (
            -row["length"],
            -row["specificity"],
            row["start"],
            row["canonical_skill_id"],
            row["alias"],
        )
    )

    selected: list[dict[str, Any]] = []
    discarded: list[dict[str, Any]] = []
    for candidate in candidates:
        overlaps = [
            chosen
            for chosen in selected
            if not (candidate["end"] <= chosen["start"] or candidate["start"] >= chosen["end"])
        ]
        if overlaps:
            discarded.append(
                {
                    **candidate,
                    "reason": "overlap",
                    "overlaps_with_cids": [chosen["cid"] for chosen in overlaps],
                    "overlaps_with_aliases": [chosen["alias"] for chosen in overlaps],
                }
            )
        else:
            selected.append(candidate)

    selected.sort(key=lambda row: (row["start"], row["end"]))
    cid_to_span_id = {
        candidate["cid"]: f"{span_prefix}-S{index}" for index, candidate in enumerate(selected)
    }
    for index, candidate in enumerate(selected):
        candidate["span_id"] = f"{span_prefix}-S{index}"

    discarded_rows: list[dict[str, Any]] = []
    spans: list[dict[str, Any]] = []
    for candidate in selected:
        actual = text[candidate["start"] : candidate["end"]]
        related = [
            row
            for row in discarded
            if candidate["cid"] in row["overlaps_with_cids"]
        ]
        discarded_view = []
        for row in related:
            discarded_view.append(
                {
                    "alias": row["alias"],
                    "start": row["start"],
                    "end": row["end"],
                    "canonical_skill_id": row["canonical_skill_id"],
                    "specificity": row["specificity"],
                    "reason": row["reason"],
                    "overlaps_with_span_id": candidate["span_id"],
                    "overlaps_with_alias": candidate["alias"],
                }
            )
            discarded_rows.append(
                {
                    "record_id": record_id,
                    "record_type": record_type,
                    "alias": row["alias"],
                    "start": row["start"],
                    "end": row["end"],
                    "canonical_skill_id": row["canonical_skill_id"],
                    "specificity": row["specificity"],
                    "reason": row["reason"],
                    "overlaps_with_span_id": candidate["span_id"],
                    "overlaps_with_alias": candidate["alias"],
                    "overlaps_with_canonical_id": candidate["canonical_skill_id"],
                }
            )
        span = {
            "span_id": candidate["span_id"],
            "record_id": record_id,
            "record_type": record_type,
            "canonical_skill_id": candidate["canonical_skill_id"],
            "canonical_name": candidate["canonical_name"],
            "category": candidate["category"],
            "specificity": candidate["specificity"],
            "vocab_entry": candidate["alias"],
            "start": candidate["start"],
            "end": candidate["end"],
            "length": candidate["length"],
            "text": actual,
            "exact_slice_ok": actual == candidate["alias"],
            "discarded_candidates": discarded_view,
        }
        spans.append(span)

    return {
        "record_id": record_id,
        "record_type": record_type,
        "text": text,
        "spans": spans,
        "discarded": discarded_rows,
        "canonical_ids": [span["canonical_skill_id"] for span in spans],
    }


def split_sentences(text: str) -> list[dict[str, Any]]:
    sentences: list[dict[str, Any]] = []
    for index, match in enumerate(re.finditer(r"[^。！？；\n]+[。！？；]?", text)):
        raw = match.group(0)
        leading = len(raw) - len(raw.lstrip())
        trailing = len(raw) - len(raw.rstrip())
        start = match.start() + leading
        end = match.end() - trailing
        if start < end:
            sentences.append(
                {
                    "sentence_index": index,
                    "start": start,
                    "end": end,
                    "text": text[start:end],
                }
            )
    return sentences


def build_skill_snippet_map(
    job_records: list[dict[str, Any]],
    snippet_records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, list[int]]]:
    snippets_by_canonical: dict[tuple[str, str], set[int]] = {}
    for snippet in snippet_records:
        split = snippet["split"]
        for span in snippet["spans"]:
            snippets_by_canonical.setdefault((split, span["canonical_skill_id"]), set()).add(
                int(snippet["snippet_id"])
            )

    rows: list[dict[str, Any]] = []
    canonical_map: dict[str, list[int]] = {}
    for job in job_records:
        split = job["split"]
        for span in job["spans"]:
            candidates = sorted(
                snippets_by_canonical.get((split, span["canonical_skill_id"]), set())
            )
            rows.append(
                {
                    "job_id": int(job["job_id"]),
                    "split": split,
                    "phrase_span_id": span["span_id"],
                    "canonical_skill_id": span["canonical_skill_id"],
                    "candidate_snippet_ids": candidates,
                }
            )
            canonical_map.setdefault(span["canonical_skill_id"], [])
            for sid in candidates:
                if sid not in canonical_map[span["canonical_skill_id"]]:
                    canonical_map[span["canonical_skill_id"]].append(sid)
    for value in canonical_map.values():
        value.sort()
    return rows, canonical_map
