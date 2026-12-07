from __future__ import annotations

import json
from pathlib import Path

from skillrag.retrieval import retrieve_for_job
from skillrag.util import read_jsonl


def _span(cid: str, span_id: str, start: int, end: int) -> dict:
    return {
        "span_id": span_id,
        "canonical_skill_id": cid,
        "start": start,
        "end": end,
        "text": "x",
        "category": cid.lower(),
    }


def test_tie_break_by_snippet_id_and_no_skill_exclusion() -> None:
    job = {
        "job_id": 1,
        "split": "train",
        "category": "A",
        "text": "aa",
        "spans": [_span("A", "J1-S0", 0, 1)],
    }

    def snippet(sid: int, spans: list[dict]) -> dict:
        return {
            "snippet_id": sid,
            "split": "train",
            "category": "A",
            "text": "aa",
            "spans": spans,
        }

    snippets = [
        snippet(9, [_span("A", "R9-S0", 0, 1)]),
        snippet(3, [_span("A", "R3-S0", 0, 1)]),
        snippet(5, []),
        snippet(7, [_span("B", "R7-S0", 0, 1)]),
    ]
    result = retrieve_for_job(
        job,
        snippets,
        ["A", "B"],
        top_k=3,
        coverage_threshold=0.5,
        similarity_weight=0.65,
        coverage_weight=0.35,
    )
    ids = [row["snippet_id"] for row in result["neighbors"]]
    assert ids[:2] == [3, 9]
    assert 5 not in ids
    tie_rows = [row for row in result["neighbors"] if row["snippet_id"] in (3, 9)]
    assert tie_rows[0]["similarity"] == tie_rows[1]["similarity"]


def test_ground_truth_retrieval_and_weights(corpus: dict[str, Path]) -> None:
    truth = json.loads((corpus["data"] / "ground_truth.json").read_text(encoding="utf-8"))
    retrieval = read_jsonl(corpus["run"] / "retrieval" / "job_retrieval.jsonl")
    for row in retrieval:
        expected = truth["jobs"][str(row["job_id"])]
        ids = [neighbor["snippet_id"] for neighbor in row["neighbors"]]
        for expected_id in expected["expected_evidence_ids"]:
            assert expected_id in ids
        weights = {n["snippet_id"]: n["evidence_weight"] for n in row["neighbors"]}
        actual_order = sorted(
            expected["expected_evidence_ids"],
            key=lambda sid: (-weights[sid], sid),
        )
        assert actual_order == expected["expected_evidence_weight_order"]


def test_weights_dedup_and_segment_reconstruction(corpus: dict[str, Path]) -> None:
    samples = read_jsonl(corpus["run"] / "samples" / "samples.jsonl")
    weights = read_jsonl(corpus["run"] / "samples" / "weights.jsonl")
    dedup = read_jsonl(corpus["run"] / "samples" / "dedup.jsonl")
    assert len(samples) == len(weights)
    dedup_by_sample: dict[int, list[dict]] = {}
    for row in dedup:
        dedup_by_sample.setdefault(row["sample_id"], []).append(row)
    for sample, weight in zip(samples, weights):
        assert 0.0 <= weight["sample_weight"] <= 1.0
        expected = (
            weight["formula"]["similarity_weight"] * weight["mean_similarity"]
            + weight["formula"]["coverage_weight"] * weight["coverage"]
        )
        assert abs(weight["sample_weight"] - min(1.0, max(0.0, expected))) < 1e-8
        for segment in sample["segments"]:
            assert (
                sample["text"][segment["final_start"] : segment["final_end"]]
                == segment["final_text"]
            )
        for row in dedup_by_sample.get(sample["sample_id"], []):
            assert set(row["merged_snippet_ids"]).issubset(
                set(sample["selected_evidence_ids"])
            )
            assert all(0 <= position <= len(sample["text"]) for position in row["merged_positions"])
        for evidence in weight["evidence_weights"]:
            if not evidence["eligible"]:
                assert evidence["weight"] == 0.0
                assert not evidence["selected"]
