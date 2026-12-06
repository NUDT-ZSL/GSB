"""Compare deterministic decisions with human-annotated sense samples."""

from __future__ import annotations
from typing import Dict, List, Optional


def _find_sample_candidate(sample: dict, candidate_index: dict) -> Optional[dict]:
    exact_key = (
        sample.get("record_id"),
        sample.get("sentence_index"),
        sample.get("start"),
        sample.get("end"),
        sample.get("term_id"),
    )
    if sample.get("start") is not None and exact_key in candidate_index["exact"]:
        return candidate_index["exact"][exact_key]
    ordinal_key = (
        sample.get("record_id"),
        sample.get("sentence_index"),
        sample.get("candidate_ordinal", sample.get("candidate_ordinal_in_sentence")),
    )
    return candidate_index["ordinal"].get(ordinal_key)


def build_candidate_index(processed_records: List[dict]) -> dict:
    exact: Dict[tuple, dict] = {}
    ordinal: Dict[tuple, dict] = {}
    for record in processed_records:
        record_id = record["record_id"]
        for candidate in record.get("candidates", []):
            exact[
                (
                    record_id,
                    candidate["sentence_index"],
                    candidate["start"],
                    candidate["end"],
                    candidate["term_id"],
                )
            ] = candidate
            ordinal[
                (
                    record_id,
                    candidate["sentence_index"],
                    candidate["candidate_ordinal_in_sentence"],
                )
            ] = candidate
    return {"exact": exact, "ordinal": ordinal}


def evaluate_samples(resources: dict, processed_records: List[dict]) -> dict:
    samples = resources.get("samples", {}).get("samples", [])
    index = build_candidate_index(processed_records)
    checks: List[dict] = []
    wrong_selections: List[dict] = []
    low_corrections: List[dict] = []

    auto_decided = 0
    auto_correct = 0
    final_decided = 0
    final_correct = 0
    missing_samples: List[dict] = []

    for sample in samples:
        candidate = _find_sample_candidate(sample, index)
        if candidate is None:
            missing_samples.append(sample)
            checks.append(
                {
                    "sample_id": sample.get("sample_id"),
                    "status": "candidate_not_found",
                    "sample": sample,
                }
            )
            continue

        gold_sense_id = sample["expected_sense_id"]
        scores = candidate.get("scores", [])
        gold_score_entry = next((item for item in scores if item["sense_id"] == gold_sense_id), None)
        gold_rank = next((position for position, item in enumerate(scores, start=1) if item["sense_id"] == gold_sense_id), None)
        candidate_sense_ids = {item["sense_id"] for item in candidate.get("candidate_senses", [])}

        raw_selected = candidate.get("auto_selected_sense_id")
        raw_low = bool(candidate.get("auto_low_confidence"))
        final_selected = candidate.get("selected_sense_id")
        final_low = bool(candidate.get("low_confidence"))

        raw_correct = raw_selected == gold_sense_id
        final_correct_flag = final_selected == gold_sense_id

        if not raw_low and raw_selected is not None:
            auto_decided += 1
            if raw_correct:
                auto_correct += 1
            else:
                selected_entry = next((item for item in scores if item["sense_id"] == raw_selected), None)
                wrong_selections.append(
                    {
                        "sample_id": sample.get("sample_id"),
                        "term": candidate["term"],
                        "term_id": candidate["term_id"],
                        "record_id": candidate["record_id"],
                        "record_path": candidate["record_path"],
                        "sentence_index": candidate["sentence_index"],
                        "matched_text": candidate["matched_text"],
                        "offset": {"start": candidate["start"], "end": candidate["end"]},
                        "expected_sense_id": gold_sense_id,
                        "selected_sense_id": raw_selected,
                        "score_gap": candidate.get("auto_score_gap"),
                        "context_snippet": candidate["sentence_text"],
                        "all_scores": scores,
                        "selected_evidence": selected_entry["evidence"] if selected_entry else [],
                        "sample_note": sample.get("note"),
                    }
                )

        if final_selected is not None and not final_low:
            final_decided += 1
            if final_correct_flag:
                final_correct += 1

        check = {
            "sample_id": sample.get("sample_id"),
            "record_id": candidate["record_id"],
            "sentence_index": candidate["sentence_index"],
            "candidate_ordinal": candidate["candidate_ordinal_in_sentence"],
            "term": candidate["term"],
            "matched_text": candidate["matched_text"],
            "expected_sense_id": gold_sense_id,
            "auto_selected_sense_id": raw_selected,
            "auto_low_confidence": raw_low,
            "auto_score_gap": candidate.get("auto_score_gap"),
            "final_selected_sense_id": final_selected,
            "decision_source": candidate.get("decision_source"),
            "raw_correct": raw_correct if not raw_low else None,
            "final_correct": final_correct_flag,
            "gold_rank_in_scores": gold_rank,
            "gold_score": gold_score_entry["score"] if gold_score_entry else None,
            "context_snippet": candidate["sentence_text"],
            "sample_note": sample.get("note"),
        }
        checks.append(check)

        if raw_low:
            low_corrections.append(
                {
                    "sample_id": sample.get("sample_id"),
                    "term": candidate["term"],
                    "term_id": candidate["term_id"],
                    "record_id": candidate["record_id"],
                    "sentence_index": candidate["sentence_index"],
                    "matched_text": candidate["matched_text"],
                    "review_uid": candidate.get("review_uid"),
                    "expected_sense_id": gold_sense_id,
                    "gold_is_candidate": gold_sense_id in candidate_sense_ids,
                    "score_gap": candidate.get("auto_score_gap"),
                    "gold_rank_in_scores": gold_rank,
                    "gold_score": gold_score_entry["score"] if gold_score_entry else None,
                    "scores": scores,
                    "low_reasons": candidate.get("low_reasons", []),
                    "context_snippet": candidate["sentence_text"],
                    "sample_note": sample.get("note"),
                }
            )

    annotated_low = len(low_corrections)
    low_corrected = sum(1 for item in low_corrections if item["gold_is_candidate"])
    total_samples = len(samples)

    return {
        "sample_total": total_samples,
        "matched_samples": total_samples - len(missing_samples),
        "missing_samples": missing_samples,
        "rule_based": {
            "decided_samples": auto_decided,
            "correct_samples": auto_correct,
            "wrong_samples": len(wrong_selections),
            "low_confidence_samples": annotated_low,
            "selection_accuracy": round(auto_correct / auto_decided, 4) if auto_decided else None,
            "conservative_sample_accuracy": round(auto_correct / total_samples, 4) if total_samples else None,
        },
        "after_teacher_confirmation": {
            "decided_samples": final_decided,
            "correct_samples": final_correct,
            "selection_accuracy": round(final_correct / final_decided, 4) if final_decided else None,
            "conservative_sample_accuracy": round(final_correct / total_samples, 4) if total_samples else None,
        },
        "low_confidence_annotation_correction": {
            "annotated_low_confidence_items": annotated_low,
            "corrected_by_annotations": low_corrected,
            "correction_rate": round(low_corrected / annotated_low, 4) if annotated_low else None,
            "items": low_corrections,
        },
        "wrong_selections": wrong_selections,
        "sample_checks": checks,
    }
