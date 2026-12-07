from __future__ import annotations

import json
from pathlib import Path

from skillrag.extraction import AliasEntry, extract_skill_spans, load_alias_entries
from skillrag.util import read_json, read_jsonl


def test_exact_slices_and_overlap_probe(corpus: dict[str, Path]) -> None:
    jobs = read_jsonl(corpus["run"] / "extraction" / "job_records.jsonl")
    snippets = read_jsonl(corpus["run"] / "extraction" / "snippet_records.jsonl")
    for record in [*jobs, *snippets]:
        for span in record["spans"]:
            assert record["text"][span["start"] : span["end"]] == span["vocab_entry"]
            assert span["exact_slice_ok"] is True

    probe = read_json(corpus["run"] / "extraction" / "overlap_probe.json")
    assert probe["passed"] is True
    assert probe["actual_selected_skill_ids"] == [
        "SKILL_PLC_DEBUG",
        "SKILL_GENERIC_DEBUG",
        "SKILL_GENERIC_DEBUG",
    ]
    discarded = probe["discarded"]
    assert any(
        row["alias"] == "程序调试"
        and row["canonical_skill_id"] == "SKILL_GENERIC_DEBUG"
        and row["overlaps_with_alias"] == "工控程序调试"
        for row in discarded
    )


def test_longer_and_more_specific_candidate_wins() -> None:
    entries = [
        AliasEntry("程序调试", "SKILL_GENERIC_DEBUG", "通用调试", 1, "generic"),
        AliasEntry("工控程序调试", "SKILL_PLC_DEBUG", "PLC 调试", 4, "plc"),
    ]
    result = extract_skill_spans(
        "工控程序调试后做程序调试",
        record_id=1,
        record_type="probe",
        entries=entries,
        span_prefix="X",
    )
    assert [span["canonical_skill_id"] for span in result["spans"]] == [
        "SKILL_PLC_DEBUG",
        "SKILL_GENERIC_DEBUG",
    ]
    assert result["discarded"][0]["overlaps_with_alias"] == "工控程序调试"

    same_length = [
        AliasEntry("联机调试", "SKILL_GENERIC_DEBUG", "通用调试", 1, "generic"),
        AliasEntry("联机调试", "SKILL_PLC_DEBUG", "PLC 调试", 4, "plc"),
    ]
    result = extract_skill_spans(
        "联机调试",
        record_id=2,
        record_type="probe",
        entries=same_length,
        span_prefix="Y",
    )
    assert result["spans"][0]["canonical_skill_id"] == "SKILL_PLC_DEBUG"


def test_skill_phrase_to_snippet_map(corpus: dict[str, Path]) -> None:
    rows = read_jsonl(corpus["run"] / "extraction" / "skill_phrase_to_snippets.jsonl")
    canonical_map = read_json(corpus["run"] / "extraction" / "skill_to_snippets.json")
    assert rows
    for row in rows:
        assert row["candidate_snippet_ids"] == sorted(row["candidate_snippet_ids"])
    assert canonical_map
    assert all(values == sorted(values) for values in canonical_map.values())
