"""Four required boundary inputs and whole-vs-byte verdict checks."""

from __future__ import annotations

import json
import random
from typing import Any

from .generator import DEFAULT_SEED, build_document
from .parser import StreamParser

BOUNDARY_CASE_NAMES = (
    "whitespace_only_gap",
    "truncated_mid_doc",
    "single_doc",
    "zero_doc",
)


def run_byte_or_whole(data: bytes, mode: str) -> dict[str, Any]:
    parser = StreamParser(coalesce_bytes=1, collect_events=True, collect_documents=True)
    if mode == "whole":
        parser.feed(data)
    elif mode == "byte":
        for byte in data:
            parser.feed_byte(byte)
    else:
        raise ValueError(f"unknown mode: {mode}")
    summary = parser.close()
    return {
        "summary": summary,
        "events": parser.events,
        "documents": parser.documents,
    }


def build_boundary_cases(seed: int = DEFAULT_SEED) -> dict[str, bytes]:
    rng = random.Random(seed ^ 0xB011D)
    first, _ = build_document(0, rng, force_cdata=True)
    second, _ = build_document(1, rng, force_cdata=True)
    single, _ = build_document(7, rng, force_cdata=True)
    truncated_source, _ = build_document(12, rng, force_cdata=True)

    tag_ends = [index + 1 for index, byte in enumerate(truncated_source) if byte == 0x3E]
    target = int(len(truncated_source) * 0.66)
    cut = min(tag_ends, key=lambda end: abs(end - target))
    cut = max(128, min(cut, len(truncated_source) - 32))
    truncated = truncated_source[:cut]

    return {
        "whitespace_only_gap": first + b" \n\t  " + second,
        "truncated_mid_doc": truncated,
        "single_doc": single + b"  \t\n",
        "zero_doc": b"   \n\t  ",
    }


def _canonical_result(result: dict[str, Any]) -> str:
    return json.dumps(
        {
            "summary": result["summary"],
            "events": result["events"],
            "documents": result["documents"],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def run_boundary_suite(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    cases = build_boundary_cases(seed)
    report: dict[str, Any] = {"seed": seed, "cases": {}}
    all_pass = True

    for name, data in cases.items():
        whole = run_byte_or_whole(data, "whole")
        strict = run_byte_or_whole(data, "byte")
        rerun = run_byte_or_whole(data, "byte")

        events_identical = whole["events"] == strict["events"]
        docs_identical = whole["documents"] == strict["documents"]
        deterministic = _canonical_result(strict) == _canonical_result(rerun)
        verdicts_match = whole["summary"]["verdict"] == strict["summary"]["verdict"]
        case_pass = events_identical and docs_identical and deterministic and verdicts_match
        all_pass = all_pass and case_pass

        report["cases"][name] = {
            "bytes": len(data),
            "whole_verdict": whole["summary"]["verdict"],
            "strict_verdict": strict["summary"]["verdict"],
            "verdicts_match": verdicts_match,
            "whole_docs": whole["documents"],
            "strict_docs": strict["documents"],
            "events_identical": events_identical,
            "documents_identical": docs_identical,
            "deterministic_rerun": deterministic,
            "pass": case_pass,
        }

    report["all_pass"] = all_pass
    return report
