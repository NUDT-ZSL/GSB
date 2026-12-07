from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from .extraction import (
    build_skill_snippet_map,
    extract_skill_spans,
    load_alias_entries,
)
from .retrieval import canonical_dimensions, retrieve_for_job
from .sampling import compose_sample
from .tokenizer import CharTokenizer
from .util import ensure_dir, read_json, read_jsonl, sha256_file, write_json, write_jsonl


def _span_row(span: dict[str, Any], record: dict[str, Any], source: str) -> dict[str, Any]:
    return {
        "source": source,
        "record_id": int(record["job_id"] if "job_id" in record else record["snippet_id"]),
        "split": record["split"],
        "record_category": record.get("category", ""),
        "record_text": record["text"],
        **span,
    }


def _extract_all(
    jobs: list[dict[str, Any]],
    snippets: list[dict[str, Any]],
    entries: list[Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    job_records: list[dict[str, Any]] = []
    for job in jobs:
        extracted = extract_skill_spans(
            text=job["text"],
            record_id=int(job["job_id"]),
            record_type="job",
            entries=entries,
            span_prefix=f"J{job['job_id']}",
        )
        job_records.append({**job, **extracted})

    snippet_records: list[dict[str, Any]] = []
    for snippet in snippets:
        extracted = extract_skill_spans(
            text=snippet["text"],
            record_id=int(snippet["snippet_id"]),
            record_type="snippet",
            entries=entries,
            span_prefix=f"R{snippet['snippet_id']}",
        )
        snippet_records.append({**snippet, **extracted})
    return job_records, snippet_records


def _check_exact_slices(job_records: list[dict[str, Any]], snippet_records: list[dict[str, Any]]) -> dict[str, Any]:
    failures: list[dict[str, Any]] = []
    checked = 0
    for record in [*job_records, *snippet_records]:
        for span in record["spans"]:
            checked += 1
            if record["text"][span["start"] : span["end"]] != span["vocab_entry"]:
                failures.append(
                    {
                        "record_id": record.get("job_id", record.get("snippet_id")),
                        "span_id": span["span_id"],
                    }
                )
            if not span["exact_slice_ok"]:
                failures.append({"record_id": record.get("job_id"), "span_id": span["span_id"]})
    return {"checked_spans": checked, "failures": failures, "passed": not failures}


def _skill_to_snippet_candidates(
    job_records: list[dict[str, Any]],
    snippet_records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, list[int]]]:
    return build_skill_snippet_map(job_records, snippet_records)


def build_artifacts(
    data_dir: str | Path,
    out_dir: str | Path,
    *,
    seed: int = 42,
    top_k: int = 6,
    max_evidence: int = 2,
    coverage_threshold: float = 0.5,
    similarity_weight: float = 0.65,
    coverage_weight: float = 0.35,
) -> dict[str, Any]:
    data_path = Path(data_dir)
    out_path = ensure_dir(out_dir)
    extraction_dir = ensure_dir(out_path / "extraction")
    retrieval_dir = ensure_dir(out_path / "retrieval")
    samples_dir = ensure_dir(out_path / "samples")

    skills = read_json(data_path / "skills.json")
    jobs = read_jsonl(data_path / "jobs.jsonl")
    snippets = read_jsonl(data_path / "resume_snippets.jsonl")
    truth = read_json(data_path / "ground_truth.json")
    entries = load_alias_entries(str(data_path / "skills.json"))

    job_records, snippet_records = _extract_all(jobs, snippets, entries)
    exact_check = _check_exact_slices(job_records, snippet_records)

    probe = truth.get("overlap_probe")
    probe_actual = None
    probe_ok = True
    if probe:
        probe_record = extract_skill_spans(
            text=probe["text"],
            record_id=0,
            record_type="overlap_probe",
            entries=entries,
            span_prefix="PROBE",
        )
        actual_ids = [span["canonical_skill_id"] for span in probe_record["spans"]]
        probe_actual = {
            "text": probe["text"],
            "selected_spans": probe_record["spans"],
            "discarded": probe_record["discarded"],
            "actual_selected_skill_ids": actual_ids,
            "expected_selected_skill_ids": probe["expected_selected_skill_ids"],
            "passed": actual_ids == probe["expected_selected_skill_ids"],
        }
        probe_ok = bool(probe_actual["passed"])

    job_span_rows: list[dict[str, Any]] = []
    snippet_span_rows: list[dict[str, Any]] = []
    discarded_rows: list[dict[str, Any]] = []
    for record in job_records:
        job_span_rows.extend(_span_row(span, record, "job") for span in record["spans"])
        discarded_rows.extend(record["discarded"])
    for record in snippet_records:
        snippet_span_rows.extend(_span_row(span, record, "snippet") for span in record["spans"])
        discarded_rows.extend(record["discarded"])

    mapping_rows, canonical_map = _skill_to_snippet_candidates(job_records, snippet_records)

    write_jsonl(extraction_dir / "job_records.jsonl", job_records)
    write_jsonl(extraction_dir / "snippet_records.jsonl", snippet_records)
    write_jsonl(extraction_dir / "job_skill_spans.jsonl", job_span_rows)
    write_jsonl(extraction_dir / "snippet_skill_spans.jsonl", snippet_span_rows)
    write_jsonl(extraction_dir / "discarded_spans.jsonl", discarded_rows)
    write_jsonl(extraction_dir / "skill_phrase_to_snippets.jsonl", mapping_rows)
    write_json(extraction_dir / "skill_to_snippets.json", canonical_map)
    write_json(extraction_dir / "exact_slice_check.json", exact_check)
    if probe_actual is not None:
        write_json(extraction_dir / "overlap_probe.json", probe_actual)

    dimensions = canonical_dimensions(skills)
    snippets_by_id = {int(row["snippet_id"]): row for row in snippet_records}
    retrieval_rows: list[dict[str, Any]] = []
    neighbor_rows: list[dict[str, Any]] = []
    for job in job_records:
        retrieval = retrieve_for_job(
            job,
            snippet_records,
            dimensions,
            top_k=top_k,
            coverage_threshold=coverage_threshold,
            similarity_weight=similarity_weight,
            coverage_weight=coverage_weight,
        )
        retrieval_rows.append(retrieval)
        for neighbor in retrieval["neighbors"]:
            neighbor_rows.append(
                {
                    "job_id": int(job["job_id"]),
                    "split": job["split"],
                    "category": job["category"],
                    **neighbor,
                }
            )
    write_jsonl(retrieval_dir / "job_retrieval.jsonl", retrieval_rows)
    write_jsonl(retrieval_dir / "neighbors.jsonl", neighbor_rows)

    samples: list[dict[str, Any]] = []
    weights: list[dict[str, Any]] = []
    dedup_rows: list[dict[str, Any]] = []
    sample_counter = 0
    for job, retrieval in zip(job_records, retrieval_rows):
        sample_counter += 1
        sample, weight, dedup = compose_sample(
            sample_id=sample_counter,
            job=job,
            retrieval=retrieval,
            snippets_by_id=snippets_by_id,
            max_evidence=max_evidence,
            coverage_threshold=coverage_threshold,
            similarity_weight=similarity_weight,
            coverage_weight=coverage_weight,
        )
        samples.append(sample)
        weights.append(weight)
        dedup_rows.extend(dedup)

    tokenizer = CharTokenizer.from_texts(sample["text"] for sample in samples)
    tokenizer.save(samples_dir / "tokenizer.json")
    for sample in samples:
        sample["token_count"] = len(tokenizer.encode(sample["text"]))
        if sample["token_count"] < 2:
            raise ValueError(f"sample {sample['sample_id']} is too short for next-token training")
    for weight in weights:
        matching = samples[weight["sample_id"] - 1]
        weight["token_count"] = int(matching["token_count"])
        matching["sample_weight"] = weight["sample_weight"]

    train_samples = [row for row in samples if row["split"] == "train"]
    heldout_samples = [row for row in samples if row["split"] == "heldout"]
    train_weights = [row for row in weights if row["split"] == "train"]
    heldout_weights = [row for row in weights if row["split"] == "heldout"]

    write_jsonl(samples_dir / "samples.jsonl", samples)
    write_jsonl(samples_dir / "train_samples.jsonl", train_samples)
    write_jsonl(samples_dir / "heldout_samples.jsonl", heldout_samples)
    write_jsonl(samples_dir / "weights.jsonl", weights)
    write_jsonl(samples_dir / "train_weights.jsonl", train_weights)
    write_jsonl(samples_dir / "heldout_weights.jsonl", heldout_weights)
    write_jsonl(samples_dir / "dedup.jsonl", dedup_rows)

    skill_index: dict[str, list[int]] = {}
    evidence_index: dict[str, list[int]] = {}
    sample_index: dict[str, Any] = {}
    for sample, weight in zip(samples, weights):
        for cid in sorted({span["canonical_skill_id"] for span in sample["final_skill_spans"]}):
            skill_index.setdefault(cid, []).append(sample["sample_id"])
        for sid in sample["selected_evidence_ids"]:
            evidence_index.setdefault(str(sid), []).append(sample["sample_id"])
        sample_index[str(sample["sample_id"])] = {
            "job_id": sample["job_id"],
            "split": sample["split"],
            "category": sample["category"],
            "selected_evidence_ids": sample["selected_evidence_ids"],
            "retrieved_neighbor_ids": sample["retrieved_neighbor_ids"],
            "excluded_low_coverage_ids": sample["excluded_low_coverage_ids"],
            "sample_weight": weight["sample_weight"],
            "segments": sample["segments"],
            "dedup_rows": [
                row for row in dedup_rows if row["sample_id"] == sample["sample_id"]
            ],
        }
    provenance = {
        "samples": sample_index,
        "skills": skill_index,
        "evidence_snippets": evidence_index,
        "weight_formula": truth.get("weight_formula", {}),
    }
    write_json(samples_dir / "provenance.json", provenance)

    config = {
        "seed": seed,
        "top_k": top_k,
        "max_evidence": max_evidence,
        "coverage_threshold": coverage_threshold,
        "similarity_weight": similarity_weight,
        "coverage_weight": coverage_weight,
        "dedupe_scope": "whole_sample_canonical_anchor",
    }
    files: dict[str, str] = {}
    for path in sorted(out_path.rglob("*")):
        if path.is_file():
            files[str(path.relative_to(out_path))] = sha256_file(path)
    manifest = {
        "config": config,
        "counts": {
            "jobs": len(job_records),
            "train_jobs": sum(1 for row in job_records if row["split"] == "train"),
            "heldout_jobs": sum(1 for row in job_records if row["split"] == "heldout"),
            "snippets": len(snippet_records),
            "samples": len(samples),
            "train_samples": len(train_samples),
            "heldout_samples": len(heldout_samples),
            "dedup_rows": len(dedup_rows),
        },
        "checks": {
            "exact_slice": exact_check,
            "overlap_probe_passed": probe_ok,
        },
        "tokenizer": {"vocab_size": tokenizer.vocab_size, "pad_id": tokenizer.pad_id},
        "files": files,
    }
    write_json(out_path / "build_manifest.json", manifest)
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build retrieval, weighted samples and provenance.")
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, default=Path("runs/seed42"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--top-k", type=int, default=6)
    parser.add_argument("--max-evidence", type=int, default=2)
    parser.add_argument("--coverage-threshold", type=float, default=0.5)
    parser.add_argument("--similarity-weight", type=float, default=0.65)
    parser.add_argument("--coverage-weight", type=float, default=0.35)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    manifest = build_artifacts(
        args.data,
        args.out,
        seed=args.seed,
        top_k=args.top_k,
        max_evidence=args.max_evidence,
        coverage_threshold=args.coverage_threshold,
        similarity_weight=args.similarity_weight,
        coverage_weight=args.coverage_weight,
    )
    print(
        f"built samples={manifest['counts']['samples']} "
        f"dedup={manifest['counts']['dedup_rows']} out={args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
