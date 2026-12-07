from __future__ import annotations

from typing import Any

from .util import clamp01, round_float


SEPARATOR = "\n"

CANONICAL_ANCHORS = {
    "plc_debug": "[PLC]",
    "servo_tuning": "[SRV]",
    "vision_inspection": "[VIS]",
    "robot_programming": "[ROB]",
    "hmi_config": "[HMI]",
    "network_config": "[NET]",
    "sensor_calibration": "[SEN]",
    "motor_control": "[MOT]",
    "safety_interlock": "[SAF]",
    "generic_debug": "[GEN]",
}


def _anchor_for(row: dict[str, Any]) -> str:
    return CANONICAL_ANCHORS.get(row["category"], f"[{row['canonical_skill_id']}]")


def _evidence_weight(
    similarity: float,
    coverage: float,
    eligible: bool,
    similarity_weight: float,
    coverage_weight: float,
) -> float:
    if not eligible:
        return 0.0
    return clamp01(similarity_weight * similarity + coverage_weight * coverage)


def compose_sample(
    sample_id: int,
    job: dict[str, Any],
    retrieval: dict[str, Any],
    snippets_by_id: dict[int, dict[str, Any]],
    max_evidence: int,
    coverage_threshold: float,
    similarity_weight: float,
    coverage_weight: float,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    neighbors = retrieval["neighbors"]
    eligible_neighbors = sorted(
        [row for row in neighbors if row["eligible"]],
        key=lambda row: (-float(row["evidence_weight"]), int(row["snippet_id"])),
    )
    selected = eligible_neighbors[:max_evidence]
    excluded = [row for row in neighbors if not row["eligible"]]

    segments: list[dict[str, Any]] = []
    raw_parts: list[str] = []
    cursor = 0
    job_text = job["text"]
    raw_parts.append(job_text)
    segments.append(
        {
            "segment_index": 0,
            "kind": "job",
            "source_id": int(job["job_id"]),
            "snippet_id": None,
            "raw_start": 0,
            "raw_end": len(job_text),
            "text": job_text,
        }
    )
    cursor = len(job_text)
    for ordinal, neighbor in enumerate(selected, start=1):
        snippet = snippets_by_id[int(neighbor["snippet_id"])]
        raw_parts.append(SEPARATOR)
        cursor += len(SEPARATOR)
        start = cursor
        raw_parts.append(snippet["text"])
        cursor += len(snippet["text"])
        segments.append(
            {
                "segment_index": ordinal,
                "kind": "evidence",
                "source_id": int(snippet["snippet_id"]),
                "snippet_id": int(snippet["snippet_id"]),
                "raw_start": start,
                "raw_end": cursor,
                "text": snippet["text"],
            }
        )
    raw_text = "".join(raw_parts)

    raw_spans: list[dict[str, Any]] = []
    for span in job["spans"]:
        raw_spans.append(
            {
                "source_span_id": span["span_id"],
                "source_kind": "job",
                "source_id": int(job["job_id"]),
                "segment_index": 0,
                "snippet_id": None,
                "canonical_skill_id": span["canonical_skill_id"],
                "category": span["category"],
                "text": span["text"],
                "raw_start": int(span["start"]),
                "raw_end": int(span["end"]),
                "dedup_scope": "query",
            }
        )
    for segment in segments[1:]:
        snippet = snippets_by_id[int(segment["source_id"])]
        for span in snippet["spans"]:
            raw_spans.append(
                {
                    "source_span_id": span["span_id"],
                    "source_kind": "evidence",
                    "source_id": int(snippet["snippet_id"]),
                    "segment_index": segment["segment_index"],
                    "snippet_id": int(snippet["snippet_id"]),
                    "canonical_skill_id": span["canonical_skill_id"],
                    "category": span["category"],
                    "text": span["text"],
                    "raw_start": segment["raw_start"] + int(span["start"]),
                    "raw_end": segment["raw_start"] + int(span["end"]),
                    "dedup_scope": "evidence",
                }
            )

    raw_spans.sort(key=lambda row: (row["raw_start"], row["raw_end"]))
    first_by_canonical: dict[str, dict[str, Any]] = {}
    duplicate_spans: list[dict[str, Any]] = []
    for row in raw_spans:
        cid = row["canonical_skill_id"]
        if cid not in first_by_canonical:
            first_by_canonical[cid] = row
        else:
            row["merged_into_span_id"] = first_by_canonical[cid]["source_span_id"]
            duplicate_spans.append(row)

    replacements = sorted(duplicate_spans, key=lambda row: row["raw_start"])
    final_chars: list[str] = []
    final_offset = 0
    raw_cursor = 0
    for row in replacements:
        start, end = row["raw_start"], row["raw_end"]
        anchor = _anchor_for(row)
        row["anchor_text"] = anchor
        chunk = raw_text[raw_cursor:start]
        final_chars.append(chunk)
        final_offset += len(chunk)
        row["merged_position"] = final_offset
        final_chars.append(anchor)
        final_offset += len(anchor)
        raw_cursor = end
    final_chars.append(raw_text[raw_cursor:])
    final_text = "".join(final_chars)

    def raw_to_final(index: int, is_end: bool = False) -> int:
        shift = 0
        for row in replacements:
            delta = len(row["anchor_text"]) - (row["raw_end"] - row["raw_start"])
            if row["raw_end"] <= index and (index > row["raw_start"] or is_end):
                shift += delta
            elif row["raw_start"] < index < row["raw_end"]:
                return row["merged_position"] + index - row["raw_start"]
        return index + shift

    final_spans: list[dict[str, Any]] = []
    for row in raw_spans:
        is_duplicate = row in duplicate_spans
        if is_duplicate:
            final_start = row["merged_position"]
            final_end = final_start + len(row["anchor_text"])
            final_text_value = row["anchor_text"]
        else:
            final_start = raw_to_final(row["raw_start"])
            final_end = raw_to_final(row["raw_end"], is_end=True)
            final_text_value = row["text"]
        final_spans.append(
            {
                "source_span_id": row["source_span_id"],
                "source_kind": row["source_kind"],
                "source_id": row["source_id"],
                "segment_index": row["segment_index"],
                "snippet_id": row["snippet_id"],
                "canonical_skill_id": row["canonical_skill_id"],
                "text": final_text_value,
                "original_text": row["text"],
                "raw_start": row["raw_start"],
                "raw_end": row["raw_end"],
                "final_start": final_start,
                "final_end": final_end,
                "deduped": is_duplicate,
                "merged_into_span_id": row.get("merged_into_span_id"),
                "anchor_text": row.get("anchor_text"),
            }
        )

    for segment in segments:
        segment["final_start"] = raw_to_final(segment["raw_start"])
        segment["final_end"] = raw_to_final(segment["raw_end"], is_end=True)
        segment["final_text"] = final_text[segment["final_start"] : segment["final_end"]]

    job_span_ids = [span["span_id"] for span in job["spans"]]
    selected_ids = [int(row["snippet_id"]) for row in selected]
    sample = {
        "sample_id": sample_id,
        "job_id": int(job["job_id"]),
        "split": job["split"],
        "category": job["category"],
        "category_name": job.get("category_name", ""),
        "text": final_text,
        "raw_text": raw_text,
        "job_text": job_text,
        "job_span_ids": job_span_ids,
        "job_skill_ids": retrieval["job_skill_ids"],
        "selected_evidence_ids": selected_ids,
        "retrieved_neighbor_ids": [int(row["snippet_id"]) for row in neighbors],
        "excluded_low_coverage_ids": [int(row["snippet_id"]) for row in excluded],
        "segments": segments,
        "final_skill_spans": final_spans,
        "dedupe_scope": "whole_sample_canonical_anchor",
        "char_length": len(final_text),
    }

    selected_skill_union: set[str] = set()
    mean_similarity = 0.0
    if selected:
        for row in selected:
            selected_skill_union.update(row["hit_skill_ids"])
        mean_similarity = sum(float(row["similarity"]) for row in selected) / len(selected)
    job_skills = set(retrieval["job_skill_ids"])
    coverage = (
        len(selected_skill_union & job_skills) / len(job_skills) if job_skills else 0.0
    )
    sample_weight = clamp01(similarity_weight * mean_similarity + coverage_weight * coverage)
    evidence_rows = []
    for row in neighbors:
        evidence_rows.append(
            {
                "snippet_id": int(row["snippet_id"]),
                "rank": int(row["rank"]),
                "similarity": row["similarity"],
                "coverage": row["coverage"],
                "eligible": bool(row["eligible"]),
                "weight": _evidence_weight(
                    float(row["similarity"]),
                    float(row["coverage"]),
                    bool(row["eligible"]),
                    similarity_weight,
                    coverage_weight,
                ),
                "selected": int(row["snippet_id"]) in selected_ids,
            }
        )
    weights = {
        "sample_id": sample_id,
        "job_id": int(job["job_id"]),
        "split": job["split"],
        "category": job["category"],
        "sample_weight": round_float(sample_weight),
        "formula": {
            "similarity_weight": similarity_weight,
            "coverage_weight": coverage_weight,
            "coverage_threshold": coverage_threshold,
            "max_evidence": max_evidence,
        },
        "mean_similarity": round_float(mean_similarity),
        "coverage": round_float(coverage),
        "selected_evidence_ids": selected_ids,
        "eligible_evidence_ids": [int(row["snippet_id"]) for row in eligible_neighbors],
        "excluded_low_coverage_ids": [int(row["snippet_id"]) for row in excluded],
        "evidence_weights": evidence_rows,
    }

    dedup_rows: list[dict[str, Any]] = []
    for cid, kept in first_by_canonical.items():
        merged = [row for row in duplicate_spans if row["canonical_skill_id"] == cid]
        if not merged:
            continue
        evidence_merged = [row for row in merged if row["source_kind"] == "evidence"]
        job_merged = [row for row in merged if row["source_kind"] == "job"]
        dedup_rows.append(
            {
                "sample_id": sample_id,
                "canonical_skill_id": cid,
                "snippet_id": kept["snippet_id"],
                "kept_span_id": kept["source_span_id"],
                "kept_source_kind": kept["source_kind"],
                "kept_source_id": kept["source_id"],
                "kept_snippet_id": kept["snippet_id"],
                "kept_segment_index": kept["segment_index"],
                "kept_position": raw_to_final(kept["raw_start"]),
                "merged_snippet_ids": sorted(
                    {int(row["snippet_id"]) for row in evidence_merged}
                ),
                "merged_job_ids": sorted({int(row["source_id"]) for row in job_merged}),
                "merged_positions": [row["merged_position"] for row in merged],
                "merged": [
                    {
                        "span_id": row["source_span_id"],
                        "source_kind": row["source_kind"],
                        "source_id": row["source_id"],
                        "snippet_id": row["snippet_id"],
                        "segment_index": row["segment_index"],
                        "original_start": row["raw_start"],
                        "original_end": row["raw_end"],
                        "original_text": row["text"],
                        "anchor_text": row["anchor_text"],
                        "merged_position": row["merged_position"],
                        "merged_into_span_id": row["merged_into_span_id"],
                    }
                    for row in merged
                ],
            }
        )

    return sample, weights, dedup_rows
