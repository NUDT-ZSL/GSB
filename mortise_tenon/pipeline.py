"""End-to-end offline pipeline for craft-process records."""

from __future__ import annotations
import csv
import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .dependency import parse_dependencies, validate_dependency
from .disambiguation import apply_teacher_confirmation, score_candidate
from .evaluation import evaluate_samples
from .ingest import annotate_process_context, build_candidates, read_record
from .resources import find_record_files, load_resources
from .storage import connect, load_confirmed_map, save_archive, save_run, upsert_review_items
from .tokenizer import tokenize_record


def write_json(path: Path, data: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_csv(path: Path, rows: List[dict], fieldnames: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def public_candidate(candidate: dict) -> dict:
    return {key: value for key, value in candidate.items() if not key.startswith("_")}


def make_review_record(candidate: dict) -> dict:
    return {
        "review_uid": candidate["occurrence_uid"],
        "occurrence_uid": candidate["occurrence_uid"],
        "record_id": candidate["record_id"],
        "record_path": candidate["record_path"],
        "file_name": candidate["file_name"],
        "work_id": candidate.get("work_id"),
        "sentence_index": candidate["sentence_index"],
        "line_number": candidate["line_number"],
        "token_id": candidate["token_id"],
        "start": candidate["start"],
        "end": candidate["end"],
        "term_id": candidate["term_id"],
        "term": candidate["term"],
        "matched_text": candidate["matched_text"],
        "process_id": candidate.get("process_id"),
        "process_name": candidate.get("process_name"),
        "process_attribution": candidate.get("process_attribution"),
        "candidate_senses": candidate["candidate_senses"],
        "scores": candidate["scores"],
        "score_gap": candidate.get("auto_score_gap"),
        "low_reasons": candidate.get("low_reasons", []),
        "context_snippet": candidate["sentence_text"],
        "dependency_neighbors": candidate.get("dependency_neighbors", []),
    }


def build_archive(processed_records: List[dict], resources: dict, generated_at: str) -> dict:
    archive_records: List[dict] = []
    flat_steps: List[dict] = []

    for processed in processed_records:
        record = processed["record"]
        steps: List[dict] = []
        for candidate in processed["candidates"]:
            sense_id = candidate.get("selected_sense_id")
            if not sense_id:
                continue
            sense_entry = resources["sense_index"][sense_id]
            sense = sense_entry["sense"]
            process = resources["process_by_id"].get(sense["process_id"], {})
            sentence_text = candidate["sentence_text"]
            start = candidate["start"]
            end = candidate["end"]
            backfilled_sentence = (
                sentence_text[:start]
                + f"{candidate['matched_text']}〔{sense_id}〕"
                + sentence_text[end:]
            )
            steps.append(
                {
                    "step_id": f"STEP-{candidate['occurrence_uid']}",
                    "occurrence_uid": candidate["occurrence_uid"],
                    "record_id": candidate["record_id"],
                    "record_path": candidate["record_path"],
                    "work_id": candidate.get("work_id"),
                    "work_name": candidate.get("work_name"),
                    "process_id": sense["process_id"],
                    "process_name": sense["process_name"],
                    "process_order": process.get("order", 99),
                    "sentence_index": candidate["sentence_index"],
                    "token_id": candidate["token_id"],
                    "start": candidate["start"],
                    "end": candidate["end"],
                    "term_id": candidate["term_id"],
                    "term": candidate["term"],
                    "matched_text": candidate["matched_text"],
                    "sense_id": sense_id,
                    "sense_label": sense["label"],
                    "definition": sense["definition"],
                    "decision_source": candidate.get("decision_source"),
                    "score_gap": candidate.get("auto_score_gap"),
                    "original_sentence": sentence_text,
                    "backfilled_sentence": backfilled_sentence,
                }
            )

        steps.sort(key=lambda step: (step["process_order"], step["sentence_index"], step["start"], step["token_id"]))
        for sequence, step in enumerate(steps, start=1):
            step["sequence"] = sequence
            flat_steps.append(dict(step))

        archive_records.append(
            {
                "record_id": record["record_id"],
                "record_path": record["path"],
                "file_name": record["file_name"],
                "work_id": record.get("work_id"),
                "work_name": record.get("work_name"),
                "apprentice": record.get("apprentice"),
                "record_date": record.get("record_date"),
                "original_text": record["raw_text"],
                "step_count": len(steps),
                "steps": steps,
            }
        )

    return {
        "schema_version": "1.0",
        "generated_at": generated_at,
        "record_count": len(archive_records),
        "step_count": len(flat_steps),
        "records": archive_records,
        "steps": flat_steps,
    }


def write_outputs(output_dir: Path, bundle: dict) -> Dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths: Dict[str, Path] = {}
    generated_at = bundle["generated_at"]
    processed_records = bundle["processed_records"]
    open_reviews = bundle["open_reviews"]
    all_reviews = bundle["all_reviews"]
    archive = bundle["archive"]
    evaluation = bundle["evaluation"]

    segmentation = {
        "schema_version": "1.0",
        "generated_at": generated_at,
        "offset_note": "Token start/end are zero-based Python character offsets within each sentence.text.",
        "records": [
            {
                "record_id": processed["record_id"],
                "record_path": processed["record_path"],
                "work_id": processed.get("work_id"),
                "work_name": processed.get("work_name"),
                "sentences": processed["tokenized_sentences"],
            }
            for processed in processed_records
        ],
    }
    paths["segmentation"] = output_dir / "segmentation.json"
    write_json(paths["segmentation"], segmentation)

    dependencies = {
        "schema_version": "1.0",
        "generated_at": generated_at,
        "arc_direction": "Each non-root arc is dependent -> head; root arc has head=null.",
        "records": [
            {
                "record_id": processed["record_id"],
                "record_path": processed["record_path"],
                "analyses": processed["dependency_analyses"],
            }
            for processed in processed_records
        ],
    }
    paths["dependencies"] = output_dir / "dependencies.json"
    write_json(paths["dependencies"], dependencies)

    candidates_output = {
        "schema_version": "1.0",
        "generated_at": generated_at,
        "records": [
            {
                "record_id": processed["record_id"],
                "record_path": processed["record_path"],
                "candidates": [public_candidate(candidate) for candidate in processed["candidates"]],
            }
            for processed in processed_records
        ],
    }
    paths["candidates"] = output_dir / "candidates.json"
    write_json(paths["candidates"], candidates_output)
    paths["disambiguation"] = output_dir / "disambiguation.json"
    write_json(
        paths["disambiguation"],
        {
            "schema_version": "1.0",
            "generated_at": generated_at,
            "gap_threshold": bundle["gap_threshold"],
            "records": candidates_output["records"],
        },
    )

    review_payload = {
        "schema_version": "1.0",
        "generated_at": generated_at,
        "gap_threshold": bundle["gap_threshold"],
        "review_count": len(open_reviews),
        "all_raw_low_count": len(all_reviews),
        "reviews": open_reviews,
    }
    paths["review_queue"] = output_dir / "review_queue.json"
    write_json(paths["review_queue"], review_payload)

    review_csv_rows = []
    for review in open_reviews:
        review_csv_rows.append(
            {
                "review_uid": review["review_uid"],
                "record_id": review["record_id"],
                "file_name": review["file_name"],
                "sentence_index": review["sentence_index"],
                "term": review["term"],
                "matched_text": review["matched_text"],
                "start": review["start"],
                "end": review["end"],
                "process_name": review.get("process_name") or "",
                "score_gap": review.get("score_gap") or "",
                "low_reasons": "；".join(review["low_reasons"]),
                "candidate_senses": json.dumps(review["candidate_senses"], ensure_ascii=False),
                "scores": json.dumps(review["scores"], ensure_ascii=False),
                "context_snippet": review["context_snippet"],
            }
        )
    paths["review_csv"] = output_dir / "review_queue.csv"
    write_csv(
        paths["review_csv"],
        review_csv_rows,
        [
            "review_uid",
            "record_id",
            "file_name",
            "sentence_index",
            "term",
            "matched_text",
            "start",
            "end",
            "process_name",
            "score_gap",
            "low_reasons",
            "candidate_senses",
            "scores",
            "context_snippet",
        ],
    )

    paths["archive_json"] = output_dir / "archive.json"
    write_json(paths["archive_json"], archive)

    paths["archive_jsonl"] = output_dir / "archive.jsonl"
    with paths["archive_jsonl"].open("w", encoding="utf-8") as handle:
        for step in archive["steps"]:
            handle.write(json.dumps(step, ensure_ascii=False, sort_keys=True) + "\n")

    archive_csv_rows = []
    for step in archive["steps"]:
        archive_csv_rows.append(
            {
                "step_id": step["step_id"],
                "record_id": step["record_id"],
                "sequence": step["sequence"],
                "process_name": step["process_name"],
                "term": step["term"],
                "matched_text": step["matched_text"],
                "sense_id": step["sense_id"],
                "sense_label": step["sense_label"],
                "decision_source": step["decision_source"],
                "sentence_index": step["sentence_index"],
                "start": step["start"],
                "end": step["end"],
                "original_sentence": step["original_sentence"],
                "backfilled_sentence": step["backfilled_sentence"],
            }
        )
    paths["archive_csv"] = output_dir / "archive.csv"
    write_csv(
        paths["archive_csv"],
        archive_csv_rows,
        [
            "step_id",
            "record_id",
            "sequence",
            "process_name",
            "term",
            "matched_text",
            "sense_id",
            "sense_label",
            "decision_source",
            "sentence_index",
            "start",
            "end",
            "original_sentence",
            "backfilled_sentence",
        ],
    )

    paths["quality_stats"] = output_dir / "quality_stats.json"
    write_json(paths["quality_stats"], evaluation)

    summary = {
        "run_id": bundle["run_id"],
        "generated_at": generated_at,
        "record_count": len(processed_records),
        "candidate_count": bundle["candidate_count"],
        "archive_step_count": archive["step_count"],
        "open_review_count": len(open_reviews),
        "raw_low_confidence_count": len(all_reviews),
        "dependency_validation_error_count": len(bundle["dependency_errors"]),
        "dependency_errors": bundle["dependency_errors"],
        "database_stats": bundle.get("database_stats", {}),
        "quality_summary": {
            "sample_total": evaluation["sample_total"],
            "rule_based": evaluation["rule_based"],
            "after_teacher_confirmation": evaluation["after_teacher_confirmation"],
            "low_confidence_annotation_correction": {
                key: value
                for key, value in evaluation["low_confidence_annotation_correction"].items()
                if key != "items"
            },
            "wrong_selection_count": len(evaluation["wrong_selections"]),
        },
        "output_files": {key: str(value) for key, value in paths.items()},
        "database_path": str(bundle["db_path"]),
    }
    paths["run_summary"] = output_dir / "run_summary.json"
    write_json(paths["run_summary"], summary)
    return paths


def run_process(
    record_dir: Path | str,
    data_dir: Path | str = None,
    output_dir: Path | str = "output",
    db_path: Path | str = "mortise_archive.db",
    gap_threshold: float = 1.0,
) -> dict:
    resources = load_resources(data_dir or Path(__file__).resolve().parent.parent / "data")
    record_paths = find_record_files(record_dir)
    output_path = Path(output_dir)
    db_file = Path(db_path)
    generated_at = now_iso()
    run_id = "run-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:8]

    connection = connect(db_file)
    try:
        confirmed_map = load_confirmed_map(connection)
        processed_records: List[dict] = []
        all_reviews: List[dict] = []
        open_reviews: List[dict] = []
        dependency_errors: List[dict] = []
        candidate_count = 0

        for path in record_paths:
            record = read_record(path)
            sentences = tokenize_record(record["raw_text"], resources["lexicon"])
            annotate_process_context(record, sentences, resources)
            analyses = []
            for sentence in sentences:
                analysis = parse_dependencies(sentence)
                errors = validate_dependency(analysis)
                if errors:
                    dependency_errors.append(
                        {
                            "record_id": record["record_id"],
                            "sentence_index": sentence["sentence_index"],
                            "errors": errors,
                        }
                    )
                analyses.append(analysis)

            candidates = build_candidates(record, sentences, analyses, resources)
            candidate_count += len(candidates)
            for candidate in candidates:
                scoring = score_candidate(candidate, resources, gap_threshold)
                confirmation = confirmed_map.get(candidate["occurrence_uid"])
                decision = apply_teacher_confirmation(candidate, scoring, confirmation)
                candidate.update(decision)
                candidate["review_uid"] = candidate["occurrence_uid"]
                if candidate["auto_low_confidence"]:
                    review = make_review_record(candidate)
                    all_reviews.append(review)
                    if confirmation is None:
                        open_reviews.append(review)

            processed_records.append(
                {
                    "record": record,
                    "record_id": record["record_id"],
                    "record_path": record["path"],
                    "work_id": record.get("work_id"),
                    "work_name": record.get("work_name"),
                    "tokenized_sentences": sentences,
                    "dependency_analyses": analyses,
                    "candidates": candidates,
                }
            )

        evaluation = evaluate_samples(resources, processed_records)
        archive = build_archive(processed_records, resources, generated_at)
        bundle = {
            "run_id": run_id,
            "generated_at": generated_at,
            "gap_threshold": gap_threshold,
            "candidate_count": candidate_count,
            "processed_records": processed_records,
            "all_reviews": all_reviews,
            "open_reviews": open_reviews,
            "archive": archive,
            "evaluation": evaluation,
            "dependency_errors": dependency_errors,
            "db_path": db_file,
        }
        output_paths = write_outputs(output_path, bundle)

        upsert_review_items(connection, run_id, all_reviews)
        save_archive(connection, archive, run_id)
        from .storage import database_stats

        db_stats = database_stats(connection)
        summary_for_db = {
            "record_count": len(processed_records),
            "candidate_count": candidate_count,
            "open_review_count": len(open_reviews),
            "archive_step_count": archive["step_count"],
            "dependency_errors": dependency_errors,
            "quality": evaluation["rule_based"],
            "low_correction": evaluation["low_confidence_annotation_correction"].get("correction_rate"),
        }
        save_run(
            connection,
            {
                "run_id": run_id,
                "started_at": generated_at,
                "record_dir": str(Path(record_dir).resolve()),
                "output_dir": str(output_path.resolve()),
                "gap_threshold": gap_threshold,
                "candidate_count": candidate_count,
                "review_count": len(all_reviews),
                "archive_step_count": archive["step_count"],
                "summary": summary_for_db,
            },
        )
        connection.commit()
        db_stats = database_stats(connection)
        run_summary_path = output_path / "run_summary.json"
        if run_summary_path.exists():
            run_summary_payload = json.loads(run_summary_path.read_text(encoding="utf-8"))
            run_summary_payload["database_stats"] = db_stats
            write_json(run_summary_path, run_summary_payload)

        return {
            "run_id": run_id,
            "record_count": len(processed_records),
            "candidate_count": candidate_count,
            "review_count": len(all_reviews),
            "open_review_count": len(open_reviews),
            "archive_step_count": archive["step_count"],
            "dependency_errors": dependency_errors,
            "evaluation": evaluation,
            "archive": archive,
            "open_reviews": open_reviews,
            "output_paths": {key: str(value) for key, value in output_paths.items()},
            "db_path": str(db_file.resolve()),
            "database_stats": db_stats,
        }
    finally:
        connection.close()
