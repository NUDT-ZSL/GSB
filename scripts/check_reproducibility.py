#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sorting_pipeline.config import load_config  # noqa: E402
from sorting_pipeline.io_utils import read_csv, write_json  # noqa: E402
from sorting_pipeline.pipeline import run_generate, run_main  # noqa: E402


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description="Rerun fixed seed and compare output fields")
    parser.add_argument("--config", default=str(ROOT / "config" / "pipeline.json"))
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--repeat-dir", default=None)
    args = parser.parse_args()
    config = load_config(args.config)
    baseline = Path(args.output_dir) if args.output_dir else ROOT / config["output_dir"]
    if not baseline.is_absolute():
        baseline = ROOT / baseline
    repeat = Path(args.repeat_dir) if args.repeat_dir else baseline / "repro_repeat"
    if not repeat.is_absolute():
        repeat = ROOT / repeat
    if repeat.resolve() == baseline.resolve():
        raise SystemExit("Baseline and repeat directories must differ")

    run_generate(args.config, repeat)
    run_main(args.config, repeat)
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "run_reference.py"),
            "--config",
            args.config,
            "--output-dir",
            str(repeat),
            "--all",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
    )

    compared_files = [
        "raw_components.csv",
        "batch_scenarios.csv",
        "synthetic_manifest.json",
        "features_normalized.csv",
        "batch_standardization.csv",
        "batch_split_manifest.csv",
        "sample_fold_assignments.csv",
        "validation_errors.csv",
        "partition_manifest.json",
        "probability_table.csv",
        "divergence.csv",
        "model_diagnostics.json",
        "calibration_interval_table.csv",
        "calibration_metrics.json",
        "rejection_decisions.csv",
        "rejection_thresholds_used.json",
        "batch_summary.csv",
        "overall_metrics.json",
        "acceptance_report.json",
        "ledger.jsonl",
        "ledger_batch_summary.json",
        "reference/reference_calibration.csv",
        "reference/field_differences.csv",
        "reference/coverage_audit.json",
    ]
    file_checks: list[dict[str, object]] = []
    for relative in compared_files:
        left = baseline / relative
        right = repeat / relative
        if not left.exists() or not right.exists():
            file_checks.append(
                {
                    "file": relative,
                    "exists_in_both": False,
                    "byte_identical": False,
                }
            )
            continue
        left_hash = sha256(left)
        right_hash = sha256(right)
        file_checks.append(
            {
                "file": relative,
                "exists_in_both": True,
                "baseline_sha256": left_hash,
                "repeat_sha256": right_hash,
                "byte_identical": left_hash == right_hash,
            }
        )

    field_mismatches: list[dict[str, object]] = []
    for relative in [
        "features_normalized.csv",
        "batch_split_manifest.csv",
        "probability_table.csv",
        "rejection_decisions.csv",
        "batch_summary.csv",
    ]:
        left_rows = read_csv(baseline / relative)
        right_rows = read_csv(repeat / relative)
        if len(left_rows) != len(right_rows):
            field_mismatches.append(
                {
                    "file": relative,
                    "row_count_baseline": len(left_rows),
                    "row_count_repeat": len(right_rows),
                }
            )
            continue
        for row_index, (left_row, right_row) in enumerate(
            zip(left_rows, right_rows), start=1
        ):
            for field, left_value in left_row.items():
                if right_row.get(field) != left_value:
                    field_mismatches.append(
                        {
                            "file": relative,
                            "row_number": row_index,
                            "field": field,
                            "baseline": left_value,
                            "repeat": right_row.get(field),
                        }
                    )
    report = {
        "status": (
            "PASS"
            if all(row["byte_identical"] for row in file_checks) and not field_mismatches
            else "FAIL"
        ),
        "seed": int(config["seed"]),
        "baseline_dir": str(baseline),
        "repeat_dir": str(repeat),
        "n_compared_files": len(file_checks),
        "n_byte_identical_files": sum(1 for row in file_checks if row["byte_identical"]),
        "n_field_mismatches": len(field_mismatches),
        "field_mismatches": field_mismatches,
        "file_checks": file_checks,
    }
    write_json(baseline / "reproducibility_audit.json", report)
    print(
        json.dumps(
            {
                "status": report["status"],
                "seed": report["seed"],
                "n_compared_files": report["n_compared_files"],
                "n_byte_identical_files": report["n_byte_identical_files"],
                "n_field_mismatches": report["n_field_mismatches"],
                "audit": str(baseline / "reproducibility_audit.json"),
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    if report["status"] != "PASS":
        raise SystemExit("Fixed-seed reproducibility check failed")


if __name__ == "__main__":
    main()
