from __future__ import annotations

import math
from typing import Any, Iterable

from .extraction import split_sentences
from .util import clamp01, round_float


def canonical_dimensions(skills: list[dict[str, Any]]) -> list[str]:
    seen: list[str] = []
    for skill in skills:
        cid = skill["canonical_id"]
        if cid not in seen:
            seen.append(cid)
    return seen


def skill_vector(spans: Iterable[dict[str, Any]], dimensions: list[str]) -> list[float]:
    counts = [0.0] * len(dimensions)
    index = {cid: i for i, cid in enumerate(dimensions)}
    for span in spans:
        cid = span["canonical_skill_id"]
        if cid in index:
            counts[index[cid]] += 1.0
    total = sum(counts)
    if total <= 0:
        return counts
    return [value / total for value in counts]


def cosine_similarity(left: list[float], right: list[float]) -> float:
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return clamp01(dot / (left_norm * right_norm))


def _snippet_skill_ids(spans: list[dict[str, Any]]) -> set[str]:
    return {span["canonical_skill_id"] for span in spans}


def retrieve_for_job(
    job: dict[str, Any],
    snippets: list[dict[str, Any]],
    dimensions: list[str],
    top_k: int,
    coverage_threshold: float,
    similarity_weight: float,
    coverage_weight: float,
) -> dict[str, Any]:
    job_skill_ids = _snippet_skill_ids(job["spans"])
    job_vector = skill_vector(job["spans"], dimensions)
    if not job_skill_ids:
        return {
            "job_id": int(job["job_id"]),
            "split": job["split"],
            "category": job["category"],
            "job_skill_ids": [],
            "neighbors": [],
        }

    candidates: list[dict[str, Any]] = []
    for snippet in snippets:
        if snippet["split"] != job["split"]:
            continue
        if not snippet["spans"]:
            continue
        snippet_skill_ids = _snippet_skill_ids(snippet["spans"])
        if not snippet_skill_ids:
            continue
        overlap = sorted(job_skill_ids & snippet_skill_ids)
        if not overlap:
            continue
        similarity = cosine_similarity(job_vector, skill_vector(snippet["spans"], dimensions))
        coverage = len(overlap) / len(job_skill_ids) if job_skill_ids else 0.0
        eligible = coverage >= coverage_threshold
        evidence_weight = (
            clamp01(similarity_weight * similarity + coverage_weight * coverage)
            if eligible
            else 0.0
        )
        candidates.append(
            {
                "snippet_id": int(snippet["snippet_id"]),
                "snippet_category": snippet["category"],
                "similarity": round_float(similarity),
                "coverage": round_float(coverage),
                "eligible": eligible,
                "evidence_weight": round_float(evidence_weight),
                "hit_skill_ids": overlap,
                "_snippet": snippet,
            }
        )

    # Stable top-k: descending similarity, then ascending numeric snippet id.
    candidates.sort(
        key=lambda row: (-round(float(row["similarity"]), 12), int(row["snippet_id"]))
    )
    neighbors: list[dict[str, Any]] = []
    for rank, candidate in enumerate(candidates[:top_k], start=1):
        snippet = candidate.pop("_snippet")
        hit_job_spans = [
            span["span_id"]
            for span in job["spans"]
            if span["canonical_skill_id"] in candidate["hit_skill_ids"]
        ]
        hit_snippet_spans = [
            span["span_id"]
            for span in snippet["spans"]
            if span["canonical_skill_id"] in candidate["hit_skill_ids"]
        ]
        sentences = split_sentences(snippet["text"])
        sentence_hits: list[dict[str, Any]] = []
        for sentence in sentences:
            spans_in_sentence = [
                span
                for span in snippet["spans"]
                if sentence["start"] <= span["start"] < sentence["end"]
            ]
            hit_spans = [
                span
                for span in spans_in_sentence
                if span["canonical_skill_id"] in candidate["hit_skill_ids"]
            ]
            if hit_spans:
                sentence_hits.append(
                    {
                        "sentence_index": sentence["sentence_index"],
                        "char_start": sentence["start"],
                        "char_end": sentence["end"],
                        "text": sentence["text"],
                        "hit_span_ids": [span["span_id"] for span in hit_spans],
                        "hit_skill_ids": sorted(
                            {span["canonical_skill_id"] for span in hit_spans}
                        ),
                    }
                )
        neighbor = {
            "rank": rank,
            "snippet_id": candidate["snippet_id"],
            "snippet_category": candidate["snippet_category"],
            "similarity": candidate["similarity"],
            "coverage": candidate["coverage"],
            "eligible": candidate["eligible"],
            "evidence_weight": candidate["evidence_weight"],
            "hit_skill_ids": candidate["hit_skill_ids"],
            "hit_job_span_ids": hit_job_spans,
            "hit_snippet_span_ids": hit_snippet_spans,
            "evidence_sentences": sentence_hits,
            "snippet_text": snippet["text"],
        }
        neighbors.append(neighbor)

    return {
        "job_id": int(job["job_id"]),
        "split": job["split"],
        "category": job["category"],
        "job_skill_ids": sorted(job_skill_ids),
        "job_span_ids": [span["span_id"] for span in job["spans"]],
        "neighbors": neighbors,
        "weight_formula": {
            "similarity_weight": similarity_weight,
            "coverage_weight": coverage_weight,
            "coverage_threshold": coverage_threshold,
            "top_k": top_k,
        },
    }
