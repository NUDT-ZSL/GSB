from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from .util import read_json, read_jsonl, write_json


def _ordered_expected_weights(neighbors: list[dict[str, Any]]) -> dict[int, float]:
    return {int(row["snippet_id"]): float(row["evidence_weight"]) for row in neighbors}


def validate_run(
    data_dir: str | Path,
    run_dir: str | Path,
    *,
    tolerance: float = 1e-8,
) -> dict[str, Any]:
    data_path = Path(data_dir)
    run_path = Path(run_dir)
    truth = read_json(data_path / "ground_truth.json")
    jobs = read_jsonl(run_path / "extraction" / "job_records.jsonl")
    snippets = read_jsonl(run_path / "extraction" / "snippet_records.jsonl")
    retrieval_rows = read_jsonl(run_path / "retrieval" / "job_retrieval.jsonl")
    samples = read_jsonl(run_path / "samples" / "samples.jsonl")
    weights = read_jsonl(run_path / "samples" / "weights.jsonl")
    dedup_rows = read_jsonl(run_path / "samples" / "dedup.jsonl")

    jobs_by_id = {int(row["job_id"]): row for row in jobs}
    snippets_by_id = {int(row["snippet_id"]): row for row in snippets}
    retrieval_by_job = {int(row["job_id"]): row for row in retrieval_rows}
    samples_by_job = {int(row["job_id"]): row for row in samples}
    weights_by_sample = {int(row["sample_id"]): row for row in weights}
    dedup_by_sample: dict[int, list[dict[str, Any]]] = {}
    for row in dedup_rows:
        dedup_by_sample.setdefault(int(row["sample_id"]), []).append(row)

    failures: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}

    exact_spans = 0
    for record in [*jobs, *snippets]:
        for span in record["spans"]:
            exact_spans += 1
            if record["text"][span["start"] : span["end"]] != span["vocab_entry"]:
                failures.append(
                    {
                        "check": "exact_slice",
                        "record_id": record.get("job_id", record.get("snippet_id")),
                        "span_id": span["span_id"],
                    }
                )
    checks["exact_slice"] = {"checked_spans": exact_spans, "passed": not any(
        row["check"] == "exact_slice" for row in failures
    )}

    probe = read_json(run_path / "extraction" / "overlap_probe.json")
    checks["overlap_probe"] = {
        "passed": bool(probe["passed"]),
        "selected_skill_ids": probe["actual_selected_skill_ids"],
        "discarded": [
            {
                "alias": row["alias"],
                "canonical_skill_id": row["canonical_skill_id"],
                "overlaps_with_alias": row["overlaps_with_alias"],
            }
            for row in probe["discarded"]
        ],
    }
    if not probe["passed"]:
        failures.append({"check": "overlap_probe", "detail": probe})

    # Per-job association and weight-order checks.
    job_failures = 0
    for job_id_text, expected in truth["jobs"].items():
        job_id = int(job_id_text)
        job = jobs_by_id.get(job_id)
        retrieval = retrieval_by_job.get(job_id)
        sample = samples_by_job.get(job_id)
        if job is None or retrieval is None or sample is None:
            failures.append({"check": "job_present", "job_id": job_id})
            job_failures += 1
            continue
        extracted = {span["canonical_skill_id"] for span in job["spans"]}
        expected_skills = set(expected["expected_skill_ids"])
        if extracted != expected_skills:
            failures.append(
                {
                    "check": "expected_skills",
                    "job_id": job_id,
                    "expected": sorted(expected_skills),
                    "actual": sorted(extracted),
                }
            )
            job_failures += 1

        neighbors = retrieval["neighbors"]
        neighbor_ids = {int(row["snippet_id"]) for row in neighbors}
        expected_evidence = [int(x) for x in expected["expected_evidence_ids"]]
        if not set(expected_evidence).issubset(neighbor_ids):
            failures.append(
                {
                    "check": "expected_evidence_retrieved",
                    "job_id": job_id,
                    "expected": expected_evidence,
                    "actual": sorted(neighbor_ids),
                }
            )
            job_failures += 1
        expected_weight_order = [int(x) for x in expected["expected_evidence_weight_order"]]
        evidence_weights = _ordered_expected_weights(neighbors)
        actual_order = sorted(
            expected_evidence,
            key=lambda sid: (
                -round(evidence_weights.get(sid, 0.0), 12),
                sid,
            ),
        )
        if actual_order != expected_weight_order:
            failures.append(
                {
                    "check": "expected_weight_order",
                    "job_id": job_id,
                    "expected": expected_weight_order,
                    "actual": actual_order,
                    "weights": {sid: evidence_weights.get(sid, 0.0) for sid in expected_evidence},
                }
            )
            job_failures += 1
        if expected_evidence[:2] != sample["selected_evidence_ids"]:
            failures.append(
                {
                    "check": "expected_evidence_selected",
                    "job_id": job_id,
                    "expected": expected_evidence[:2],
                    "actual": sample["selected_evidence_ids"],
                }
            )
            job_failures += 1
        sample_dedup = dedup_by_sample.get(int(sample["sample_id"]), [])
        dedup_ids = {row["canonical_skill_id"] for row in sample_dedup}
        expected_dup = set(expected["expected_duplicate_skill_ids"])
        if not expected_dup.issubset(dedup_ids):
            failures.append(
                {
                    "check": "expected_dedup",
                    "job_id": job_id,
                    "expected": sorted(expected_dup),
                    "actual": sorted(dedup_ids),
                }
            )
            job_failures += 1
        for row in sample_dedup:
            if not set(row["merged_snippet_ids"]).issubset(set(sample["selected_evidence_ids"])):
                failures.append(
                    {
                        "check": "dedup_source_ids",
                        "sample_id": sample["sample_id"],
                        "row": row,
                    }
                )
                job_failures += 1
            for pos in row["merged_positions"]:
                if not (0 <= int(pos) <= len(sample["text"])):
                    failures.append(
                        {
                            "check": "dedup_position",
                            "sample_id": sample["sample_id"],
                            "position": pos,
                            "text_length": len(sample["text"]),
                        }
                    )
                    job_failures += 1

        # Every selected segment must reconstruct from the final text.
        for segment in sample["segments"]:
            final_slice = sample["text"][segment["final_start"] : segment["final_end"]]
            if final_slice != segment["final_text"]:
                failures.append(
                    {
                        "check": "segment_reconstruct",
                        "sample_id": sample["sample_id"],
                        "segment_index": segment["segment_index"],
                    }
                )
                job_failures += 1
        for span in sample["final_skill_spans"]:
            if span["deduped"]:
                if (
                    span["final_start"] >= span["final_end"]
                    or sample["text"][span["final_start"] : span["final_end"]]
                    != span["anchor_text"]
                ):
                    failures.append(
                        {
                            "check": "dedup_anchor_reconstruct",
                            "sample_id": sample["sample_id"],
                            "span": span,
                        }
                    )
                    job_failures += 1
            else:
                if sample["text"][span["final_start"] : span["final_end"]] != span["text"]:
                    failures.append(
                        {
                            "check": "span_reconstruct",
                            "sample_id": sample["sample_id"],
                            "span": span,
                        }
                    )
                    job_failures += 1
        for cid in {span["canonical_skill_id"] for span in sample["final_skill_spans"]}:
            kept_surface = [
                span for span in sample["final_skill_spans"]
                if span["canonical_skill_id"] == cid and not span["deduped"]
            ]
            if len(kept_surface) != 1:
                failures.append(
                    {
                        "check": "single_surface_per_skill",
                        "sample_id": sample["sample_id"],
                        "canonical_skill_id": cid,
                        "kept_surface_spans": len(kept_surface),
                    }
                )
                job_failures += 1

    checks["job_associations"] = {
        "checked_jobs": len(truth["jobs"]),
        "failures": job_failures,
        "passed": job_failures == 0,
    }

    no_skill_ids = {
        int(row["snippet_id"]) for row in snippets if not row["spans"]
    }
    no_skill_in_neighbors = [
        {"job_id": row["job_id"], "snippet_id": neighbor["snippet_id"]}
        for row in retrieval_rows
        for neighbor in row["neighbors"]
        if int(neighbor["snippet_id"]) in no_skill_ids
    ]
    checks["no_skill_snippet_excluded"] = {
        "passed": not no_skill_in_neighbors,
        "violations": no_skill_in_neighbors,
    }
    if no_skill_in_neighbors:
        failures.extend(
            [{"check": "no_skill_snippet_excluded", **row} for row in no_skill_in_neighbors]
        )

    neighbor_sort_failures: list[dict[str, Any]] = []
    for row in retrieval_rows:
        neighbors = row["neighbors"]
        key = [
            (-round(float(item["similarity"]), 12), int(item["snippet_id"]))
            for item in neighbors
        ]
        if key != sorted(key):
            neighbor_sort_failures.append({"job_id": row["job_id"]})
    checks["stable_similarity_sort"] = {
        "passed": not neighbor_sort_failures,
        "violations": neighbor_sort_failures,
    }
    failures.extend(
        [{"check": "stable_similarity_sort", **row} for row in neighbor_sort_failures]
    )

    neighbor_hit_failures = [
        {"job_id": row["job_id"], "snippet_id": neighbor["snippet_id"]}
        for row in retrieval_rows
        for neighbor in row["neighbors"]
        if not neighbor["hit_skill_ids"]
    ]
    checks["neighbor_has_skill_hit"] = {
        "passed": not neighbor_hit_failures,
        "violations": neighbor_hit_failures,
    }
    failures.extend(
        [{"check": "neighbor_has_skill_hit", **row} for row in neighbor_hit_failures]
    )

    weights_in_range = True
    formula_failures: list[dict[str, Any]] = []
    for weight in weights:
        sample = samples_by_job.get(int(weight["job_id"]))
        if sample is None:
            failures.append({"check": "weight_sample_link", "sample_id": weight["sample_id"]})
            weights_in_range = False
            continue
        value = float(weight["sample_weight"])
        if not (0.0 <= value <= 1.0 + tolerance):
            weights_in_range = False
            failures.append({"check": "weight_range", "sample_id": weight["sample_id"], "value": value})
        formula = weight["formula"]
        expected_weight = (
            float(formula["similarity_weight"]) * float(weight["mean_similarity"])
            + float(formula["coverage_weight"]) * float(weight["coverage"])
        )
        expected_weight = max(0.0, min(1.0, expected_weight))
        if abs(expected_weight - value) > tolerance:
            formula_failures.append(
                {
                    "sample_id": weight["sample_id"],
                    "expected": expected_weight,
                    "actual": value,
                }
            )
        for evidence in weight["evidence_weights"]:
            if float(evidence["coverage"]) < float(formula["coverage_threshold"]):
                if float(evidence["weight"]) != 0.0:
                    formula_failures.append(
                        {
                            "sample_id": weight["sample_id"],
                            "snippet_id": evidence["snippet_id"],
                            "reason": "below_threshold_nonzero",
                        }
                    )
            elif abs(
                float(evidence["similarity"]) * float(formula["similarity_weight"])
                + float(evidence["coverage"]) * float(formula["coverage_weight"])
                - float(evidence["weight"])
            ) > tolerance:
                formula_failures.append(
                    {
                        "sample_id": weight["sample_id"],
                        "snippet_id": evidence["snippet_id"],
                        "reason": "evidence_formula",
                    }
                )
    checks["weights"] = {
        "passed": weights_in_range and not formula_failures,
        "in_range": weights_in_range,
        "formula_failures": formula_failures,
    }
    failures.extend([{"check": "weight_formula", **row} for row in formula_failures])

    if not weights:
        failures.append({"check": "weights_nonempty"})
    checks["weight_mean"] = (
        sum(float(row["sample_weight"]) for row in weights) / len(weights)
        if weights
        else None
    )

    passed = not failures
    report = {
        "passed": passed,
        "checks": checks,
        "failures": failures,
        "failure_count": len(failures),
    }
    write_json(run_path / "validation_report.json", report)
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Validate synthetic ground truth, extraction and weights.")
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--run", type=Path, default=Path("runs/seed42"))
    parser.add_argument("--tolerance", type=float, default=1e-8)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = validate_run(args.data, args.run, tolerance=args.tolerance)
    print(
        f"validation_passed={report['passed']} failures={report['failure_count']} "
        f"weight_mean={report['checks'].get('weight_mean')}"
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
