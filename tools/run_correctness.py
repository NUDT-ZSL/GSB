#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_accounts  # noqa: E402


ROOT = Path(__file__).resolve().parent.parent
KERNEL = ROOT / "build" / "tilecheck"
REFERENCE_TOOL = ROOT / "tools" / "reference_check.py"


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    process = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
    if process.returncode != 0:
        print("COMMAND FAILED:", " ".join(command))
        print("STDOUT:\n", process.stdout)
        print("STDERR:\n", process.stderr)
        raise SystemExit(process.returncode)
    return process


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare_paths(kernel_path: Path, reference_path: Path) -> dict[str, Any]:
    kernel_records = compare_accounts.load_jsonl(kernel_path)
    reference_records = compare_accounts.load_jsonl(reference_path)
    differences: list[str] = []
    for block_id in sorted(set(reference_records) & set(kernel_records)):
        differences.extend(
            compare_accounts.compare_record(
                block_id, kernel_records[block_id], reference_records[block_id]
            )
        )
    missing = sorted(set(reference_records) - set(kernel_records))
    extra = sorted(set(kernel_records) - set(reference_records))
    failed_blocks = {detail.split(":", 1)[0] for detail in differences}
    failed_blocks.update(missing)
    return {
        "kernel": str(kernel_path.relative_to(ROOT)),
        "reference": str(reference_path.relative_to(ROOT)),
        "kernel_blocks": len(kernel_records),
        "reference_blocks": len(reference_records),
        "difference_blocks": len(failed_blocks),
        "field_differences": len(differences),
        "missing": missing,
        "extra": extra,
        "first_details": differences[:10],
    }


def run_kernel(manifest_relative: str, output_relative: str, jobs: int, batch_id: str) -> Path:
    output = ROOT / output_relative
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(KERNEL), "check",
        "--manifest", manifest_relative,
        "--root", str(ROOT),
        "--accounts", output_relative,
        "--run-log", "results/run-observations.jsonl",
        "--batch-id", batch_id,
        "--jobs", str(jobs),
    ]
    run_command(command)
    return output


def run_reference(manifest_relative: str, output_relative: str) -> Path:
    output = ROOT / output_relative
    output.parent.mkdir(parents=True, exist_ok=True)
    run_command([
        sys.executable, str(REFERENCE_TOOL),
        "--manifest", manifest_relative,
        "--output", output_relative,
        "--root", ".",
    ])
    return output


def main() -> int:
    if not KERNEL.exists():
        print("kernel missing; run scripts/build.sh first", file=sys.stderr)
        return 2

    reports: list[dict[str, Any]] = []
    manifest_paths = sorted((ROOT / "corpus" / "manifests").glob("*.jsonl"))
    for manifest_path in manifest_paths:
        stem = manifest_path.stem
        manifest_relative = str(Path("corpus") / "manifests" / manifest_path.name)
        reference_relative = str(Path("corpus") / "reference" / f"{stem}.jsonl")
        kernel_relative = str(Path("results") / "kernel" / f"{stem}.jsonl")
        run_reference(manifest_relative, reference_relative)
        kernel_path = run_kernel(manifest_relative, kernel_relative, 8, f"correctness-{stem}")
        report = compare_paths(kernel_path, ROOT / reference_relative)
        reports.append(report)
        print(
            f"{stem}: blocks={report['compared_blocks' if 'compared_blocks' in report else 'kernel_blocks']} "
            f"difference_blocks={report['difference_blocks']} field_differences={report['field_differences']}"
        )

    canonical_reference = ROOT / "corpus" / "reference" / "main-sorted.jsonl"

    jobs1_sorted = run_kernel(
        "corpus/manifests/main-sorted.jsonl",
        "results/kernel/main-sorted-jobs1.jsonl", 1, "correctness-main-jobs1"
    )
    reports.append(compare_paths(jobs1_sorted, canonical_reference))

    jobs1_shuffled = run_kernel(
        "corpus/manifests/main-shuffled.jsonl",
        "results/kernel/main-shuffled-jobs1.jsonl", 1, "correctness-shuffled-jobs1"
    )
    reports.append(compare_paths(
        jobs1_shuffled, ROOT / "corpus" / "reference" / "main-shuffled.jsonl"
    ))

    determinism_a = run_kernel(
        "corpus/manifests/main-sorted.jsonl",
        "results/kernel/determinism-a.jsonl", 8, "determinism-a"
    )
    determinism_b = run_kernel(
        "corpus/manifests/main-sorted.jsonl",
        "results/kernel/determinism-b.jsonl", 8, "determinism-b"
    )
    hash_a = sha256_file(determinism_a)
    hash_b = sha256_file(determinism_b)
    determinism_report = {
        "accounts_sha256_a": hash_a,
        "accounts_sha256_b": hash_b,
        "byte_identical": hash_a == hash_b,
    }
    print(f"determinism byte-identical: {determinism_report['byte_identical']}")

    order_cross_checks: list[dict[str, Any]] = []
    for name in ["main-shuffled", "main-reversed"]:
        kernel_path = ROOT / "results" / "kernel" / f"{name}.jsonl"
        order_cross_checks.append(compare_paths(kernel_path, canonical_reference))

    split_records: dict[str, dict[str, Any]] = {}
    for split_path in sorted((ROOT / "results" / "kernel").glob("split-96-*.jsonl")):
        split_records.update(compare_accounts.load_jsonl(split_path))
    canonical_records = compare_accounts.load_jsonl(canonical_reference)
    split_differences: list[str] = []
    for block_id, kernel_record in split_records.items():
        split_differences.extend(
            compare_accounts.compare_record(block_id, kernel_record, canonical_records[block_id])
        )
    split_report = {
        "split_blocks": len(split_records),
        "canonical_blocks": len(canonical_records),
        "difference_blocks": len({d.split(":", 1)[0] for d in split_differences}),
        "field_differences": len(split_differences),
        "first_details": split_differences[:10],
    }
    print(
        f"split-union: blocks={split_report['split_blocks']} "
        f"difference_blocks={split_report['difference_blocks']}"
    )

    total_difference_blocks = sum(report["difference_blocks"] for report in reports)
    order_failures = sum(report["difference_blocks"] for report in order_cross_checks)
    success = (
        total_difference_blocks == 0
        and order_failures == 0
        and split_report["difference_blocks"] == 0
        and determinism_report["byte_identical"]
    )
    report = {
        "success": success,
        "manifest_reports": reports,
        "order_cross_reports": order_cross_checks,
        "determinism": determinism_report,
        "split_union": split_report,
        "total_difference_blocks": total_difference_blocks + order_failures + split_report["difference_blocks"],
    }
    output_path = ROOT / "results" / "correctness-report.json"
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"correctness report written: {output_path.relative_to(ROOT)}")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
