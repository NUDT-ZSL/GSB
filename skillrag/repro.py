from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from typing import Any

from .pipeline import build_artifacts
from .util import read_jsonl, sha256_file, write_json


COMPARED_FILES = [
    "samples/samples.jsonl",
    "samples/weights.jsonl",
    "samples/dedup.jsonl",
    "retrieval/job_retrieval.jsonl",
    "extraction/job_skill_spans.jsonl",
    "extraction/snippet_skill_spans.jsonl",
]


def _first_jsonl_diff(left_path: Path, right_path: Path) -> dict[str, Any] | None:
    left = read_jsonl(left_path)
    right = read_jsonl(right_path)
    if len(left) != len(right):
        return {"reason": "row_count", "left": len(left), "right": len(right)}
    for index, (a, b) in enumerate(zip(left, right)):
        if a != b:
            return {"reason": "row_mismatch", "zero_based_row": index, "left": a, "right": b}
    return None


def repro_check(
    data_dir: str | Path,
    *,
    seed: int = 42,
    top_k: int = 6,
    max_evidence: int = 2,
    coverage_threshold: float = 0.5,
    similarity_weight: float = 0.65,
    coverage_weight: float = 0.35,
    keep_dir: str | Path | None = None,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    if keep_dir is not None:
        first = Path(keep_dir) / "run_a"
        second = Path(keep_dir) / "run_b"
        for path in (first, second):
            path.mkdir(parents=True, exist_ok=True)
        build_artifacts(
            data_dir,
            first,
            seed=seed,
            top_k=top_k,
            max_evidence=max_evidence,
            coverage_threshold=coverage_threshold,
            similarity_weight=similarity_weight,
            coverage_weight=coverage_weight,
        )
        build_artifacts(
            data_dir,
            second,
            seed=seed,
            top_k=top_k,
            max_evidence=max_evidence,
            coverage_threshold=coverage_threshold,
            similarity_weight=similarity_weight,
            coverage_weight=coverage_weight,
        )
        cleanup = None
    else:
        cleanup = tempfile.TemporaryDirectory(prefix="skillrag-repro-")
        first = Path(cleanup.name) / "run_a"
        second = Path(cleanup.name) / "run_b"
        first.mkdir(parents=True, exist_ok=True)
        second.mkdir(parents=True, exist_ok=True)
        build_artifacts(
            data_dir,
            first,
            seed=seed,
            top_k=top_k,
            max_evidence=max_evidence,
            coverage_threshold=coverage_threshold,
            similarity_weight=similarity_weight,
            coverage_weight=coverage_weight,
        )
        build_artifacts(
            data_dir,
            second,
            seed=seed,
            top_k=top_k,
            max_evidence=max_evidence,
            coverage_threshold=coverage_threshold,
            similarity_weight=similarity_weight,
            coverage_weight=coverage_weight,
        )

    results: list[dict[str, Any]] = []
    for relative in COMPARED_FILES:
        left_path = first / relative
        right_path = second / relative
        left_hash = sha256_file(left_path)
        right_hash = sha256_file(right_path)
        row_diff = None if left_hash == right_hash else _first_jsonl_diff(left_path, right_path)
        results.append(
            {
                "file": relative,
                "identical": left_hash == right_hash,
                "sha256": left_hash,
                "first_diff": row_diff,
            }
        )
    report = {
        "seed": seed,
        "compared_files": COMPARED_FILES,
        "all_identical": all(row["identical"] for row in results),
        "results": results,
    }
    if report_path is None and keep_dir is not None:
        report_path = Path(keep_dir) / "repro_report.json"
    if report_path is not None:
        write_json(report_path, report)
    if cleanup is not None:
        cleanup.cleanup()
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Rebuild twice with the same seed and diff tables.")
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--top-k", type=int, default=6)
    parser.add_argument("--max-evidence", type=int, default=2)
    parser.add_argument("--coverage-threshold", type=float, default=0.5)
    parser.add_argument("--similarity-weight", type=float, default=0.65)
    parser.add_argument("--coverage-weight", type=float, default=0.35)
    parser.add_argument("--keep-dir", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=Path("repro_report.json"))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report = repro_check(
        args.data,
        seed=args.seed,
        top_k=args.top_k,
        max_evidence=args.max_evidence,
        coverage_threshold=args.coverage_threshold,
        similarity_weight=args.similarity_weight,
        coverage_weight=args.coverage_weight,
        keep_dir=args.keep_dir,
        report_path=args.report,
    )
    print(
        f"repro_all_identical={report['all_identical']} "
        f"files={[row['file'] for row in report['results'] if not row['identical']]}"
    )
    return 0 if report["all_identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
