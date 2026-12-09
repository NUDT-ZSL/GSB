#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare_accounts  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
KERNEL_ASAN = ROOT / "build" / "tilecheck-asan"
REFERENCE_TOOL = ROOT / "tools" / "reference_check.py"

CASES = [
    {
        "name": "boundary",
        "manifest": "corpus/manifests/boundary.jsonl",
        "reference": "corpus/reference/boundary.jsonl",
        "accounts": "results/kernel/asan-boundary.jsonl",
        "jobs": "4",
    },
    {
        "name": "main",
        "manifest": "corpus/manifests/main-sorted.jsonl",
        "reference": "corpus/reference/main-sorted.jsonl",
        "accounts": "results/kernel/asan-main.jsonl",
        "jobs": "8",
    },
    {
        "name": "memory-512",
        "manifest": "corpus/manifests/memory-512.jsonl",
        "reference": "corpus/reference/memory-512.jsonl",
        "accounts": "results/kernel/asan-memory-512.jsonl",
        "jobs": "8",
    },
]


def compare(kernel_path: Path, reference_path: Path) -> dict[str, int]:
    kernel_records = compare_accounts.load_jsonl(kernel_path)
    reference_records = compare_accounts.load_jsonl(reference_path)
    differences: list[str] = []
    for block_id in sorted(set(reference_records) & set(kernel_records)):
        differences.extend(
            compare_accounts.compare_record(
                block_id, kernel_records[block_id], reference_records[block_id]
            )
        )
    return {
        "kernel_blocks": len(kernel_records),
        "reference_blocks": len(reference_records),
        "difference_blocks": len({detail.split(":", 1)[0] for detail in differences}),
        "field_differences": len(differences),
    }


def main() -> int:
    if not KERNEL_ASAN.exists():
        print("missing build/tilecheck-asan; run 'make asan' first", file=sys.stderr)
        return 2

    environment = os.environ.copy()
    environment["ASAN_OPTIONS"] = (
        "detect_leaks=1:halt_on_error=1:abort_on_error=0:allocator_may_return_null=1"
    )
    environment["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"

    reports: list[dict[str, Any]] = []
    success = True
    for case in CASES:
        reference_path = ROOT / case["reference"]
        if not reference_path.exists():
            reference_process = subprocess.run(
                [sys.executable, str(REFERENCE_TOOL), "--manifest", case["manifest"],
                 "--output", case["reference"], "--root", "."],
                cwd=ROOT, text=True, capture_output=True,
            )
            if reference_process.returncode != 0:
                print(reference_process.stderr)
                return reference_process.returncode

        accounts_path = ROOT / case["accounts"]
        accounts_path.parent.mkdir(parents=True, exist_ok=True)
        stderr_path = ROOT / "results" / f"asan-{case['name']}.stderr"
        stdout_path = ROOT / "results" / f"asan-{case['name']}.stdout"
        command = [
            str(KERNEL_ASAN), "check",
            "--manifest", case["manifest"],
            "--root", str(ROOT),
            "--accounts", case["accounts"],
            "--batch-id", f"asan-{case['name']}",
            "--jobs", case["jobs"],
        ]
        process = subprocess.run(
            command, cwd=ROOT, text=True, capture_output=True, env=environment
        )
        stderr_path.write_text(process.stderr, encoding="utf-8")
        stdout_path.write_text(process.stdout, encoding="utf-8")
        comparison = compare(accounts_path, reference_path) if process.returncode == 0 else None
        case_success = (
            process.returncode == 0
            and not process.stderr.strip()
            and comparison is not None
            and comparison["difference_blocks"] == 0
        )
        success = success and case_success
        report = {
            "name": case["name"],
            "returncode": process.returncode,
            "stderr_bytes": len(process.stderr.encode("utf-8")),
            "sanitizer_output": process.stderr.strip()[:4000],
            "comparison": comparison,
            "success": case_success,
        }
        reports.append(report)
        print(json.dumps({
            "case": case["name"],
            "returncode": process.returncode,
            "stderr_bytes": report["stderr_bytes"],
            "comparison": comparison,
            "success": case_success,
        }, ensure_ascii=False, sort_keys=True))

    output = ROOT / "results" / "sanitizer-report.json"
    output.write_text(
        json.dumps({"success": success, "cases": reports}, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"sanitizer report written: {output.relative_to(ROOT)}")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
