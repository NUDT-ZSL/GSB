from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .util import read_json, read_jsonl, write_json


def _load_run(run_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    samples = read_jsonl(run_dir / "samples" / "samples.jsonl")
    weights = read_jsonl(run_dir / "samples" / "weights.jsonl")
    provenance = read_json(run_dir / "samples" / "provenance.json")
    batches = read_jsonl(run_dir / "training" / "batch_manifest.jsonl") if (
        run_dir / "training" / "batch_manifest.jsonl"
    ).exists() else []
    return samples, weights, provenance, batches


def inspect_sample(run_dir: Path, sample_id: int) -> dict[str, Any]:
    samples, weights, provenance, batches = _load_run(run_dir)
    sample = next((row for row in samples if int(row["sample_id"]) == sample_id), None)
    weight = next((row for row in weights if int(row["sample_id"]) == sample_id), None)
    if sample is None or weight is None:
        raise SystemExit(f"sample {sample_id} not found in {run_dir}")
    matching_batches = [
        row
        for row in batches
        if sample_id in [int(x) for x in row["sample_ids"]]
    ]
    dedup_rows = provenance["samples"].get(str(sample_id), {}).get("dedup_rows", [])
    return {
        "sample_id": sample_id,
        "sample": sample,
        "weight": weight,
        "dedup": dedup_rows,
        "training_batches": matching_batches,
    }


def inspect_skill(run_dir: Path, skill_id: str) -> dict[str, Any]:
    samples, weights, provenance, _ = _load_run(run_dir)
    sample_ids = [int(x) for x in provenance["skills"].get(skill_id, [])]
    rows = []
    for sample_id in sample_ids:
        sample = next(row for row in samples if int(row["sample_id"]) == sample_id)
        weight = next(row for row in weights if int(row["sample_id"]) == sample_id)
        rows.append(
            {
                "sample_id": sample_id,
                "job_id": sample["job_id"],
                "split": sample["split"],
                "category": sample["category"],
                "sample_weight": weight["sample_weight"],
                "selected_evidence_ids": sample["selected_evidence_ids"],
                "dedup_for_skill": [
                    row for row in provenance["samples"][str(sample_id)]["dedup_rows"]
                    if row["canonical_skill_id"] == skill_id
                ],
            }
        )
    return {"skill_id": skill_id, "sample_count": len(rows), "samples": rows}


def inspect_evidence(run_dir: Path, snippet_id: int) -> dict[str, Any]:
    samples, weights, provenance, _ = _load_run(run_dir)
    sample_ids = [int(x) for x in provenance["evidence_snippets"].get(str(snippet_id), [])]
    rows = []
    for sample_id in sample_ids:
        sample = next(row for row in samples if int(row["sample_id"]) == sample_id)
        weight = next(row for row in weights if int(row["sample_id"]) == sample_id)
        rows.append(
            {
                "sample_id": sample_id,
                "job_id": sample["job_id"],
                "split": sample["split"],
                "category": sample["category"],
                "sample_weight": weight["sample_weight"],
                "segments": [
                    segment for segment in sample["segments"] if segment["source_id"] == snippet_id
                ],
            }
        )
    return {"snippet_id": snippet_id, "sample_count": len(rows), "samples": rows}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Inspect sample provenance and weights.")
    parser.add_argument("--run", type=Path, default=Path("runs/seed42"))
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--sample-id", type=int)
    group.add_argument("--skill", type=str)
    group.add_argument("--evidence", type=int)
    parser.add_argument("--out", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.sample_id is not None:
        result = inspect_sample(args.run, args.sample_id)
    elif args.skill is not None:
        result = inspect_skill(args.run, args.skill)
    else:
        result = inspect_evidence(args.run, int(args.evidence))
    if args.out:
        write_json(args.out, result)
    else:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
