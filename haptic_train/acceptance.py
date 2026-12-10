from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .generate import generate_datasets
from .reference import build_reference
from .schema import direct_sample_summary

PROJECT_ROOT = Path(__file__).resolve().parent.parent

TIERS: list[dict[str, Any]] = [
    {
        "name": "mb04-window016-shuffle101",
        "microbatch_size": 4,
        "accumulation_window_records": 16,
        "order": "shuffle",
        "seed": 101,
    },
    {
        "name": "mb08-window032-shuffle202",
        "microbatch_size": 8,
        "accumulation_window_records": 32,
        "order": "shuffle",
        "seed": 202,
    },
    {
        "name": "mb16-window064-shuffle303",
        "microbatch_size": 16,
        "accumulation_window_records": 64,
        "order": "shuffle",
        "seed": 303,
    },
    {
        "name": "mb32-window128-shuffle404",
        "microbatch_size": 32,
        "accumulation_window_records": 128,
        "order": "shuffle",
        "seed": 404,
    },
    {
        "name": "mb64-window256-reverse",
        "microbatch_size": 64,
        "accumulation_window_records": 256,
        "order": "reverse",
        "seed": 1,
    },
    {
        "name": "mb01-window001-source",
        "microbatch_size": 1,
        "accumulation_window_records": 1,
        "order": "source",
        "seed": 1,
    },
]


def ensure_data(data_root: Path, scales: Sequence[str], rebuild: bool) -> dict[str, Path]:
    required = [
        data_root / "edge" / "samples.tsv",
        data_root / "base" / "samples.tsv",
        data_root / "triple" / "samples.tsv",
        data_root / "initial_parameters.pt",
    ]
    if rebuild or not all(path.exists() for path in required):
        generate_datasets(data_root)

    for scale in scales:
        dataset = data_root / scale
        reference_file = dataset / "reference" / "reference_outputs.npz"
        if rebuild or not reference_file.exists():
            build_reference(dataset)
    return {scale: data_root / scale for scale in scales}


def run_command(command: list[str], *, timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def tier_cli_args(tier: dict[str, Any]) -> list[str]:
    return [
        "--microbatch-size",
        str(tier["microbatch_size"]),
        "--accumulation-window-records",
        str(tier["accumulation_window_records"]),
        "--order",
        str(tier["order"]),
        "--seed",
        str(tier["seed"]),
    ]


def hash_npz_arrays(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    archive = np.load(path, allow_pickle=False)
    hashes: dict[str, str] = {}
    for name in sorted(archive.files):
        array = np.ascontiguousarray(archive[name])
        digest = hashlib.sha256(
            name.encode("utf-8") + b"\0" + str(array.shape).encode() + b"\0" + array.tobytes()
        ).hexdigest()
        hashes[name] = digest
    return hashes


def audit_persisted_csv(run_dir: Path, scale: str, data_root: Path) -> dict[str, Any]:
    import csv

    accounting_path = run_dir / "record_accounting.csv"
    attribution_path = run_dir / "record_index_attribution.csv"
    expected = direct_sample_summary(data_root / scale / "samples.tsv")
    with accounting_path.open("r", encoding="utf-8", newline="") as handle:
        accounting = list(csv.DictReader(handle))
    actual_weight = math.fsum(float(row["valid_contact_weight"]) for row in accounting)
    expected_weight = float(expected["weighted_valid_contact_sum"])
    weight_error = abs(actual_weight - expected_weight) / max(abs(expected_weight), 1e-300)
    record_ids = [int(row["record_id"]) for row in accounting]
    window_by_record = {int(row["record_id"]): int(row["window_id"]) for row in accounting}
    padding_zero = all(float(row["tail_padding_gradient_contribution"]) == 0.0 for row in accounting)
    dispositions_present = all(row["disposition"] and row["disposition_reason"] for row in accounting)

    attribution_ok = True
    if attribution_path.exists():
        with attribution_path.open("r", encoding="utf-8", newline="") as handle:
            attributions = list(csv.DictReader(handle))
        attribution_ok = all(
            int(row["window_id"]) == window_by_record.get(int(row["record_id"]), -1)
            for row in attributions
        )

    passed = (
        len(accounting) == int(expected["record_count"])
        and len(set(record_ids)) == len(record_ids)
        and len(window_by_record) == len(accounting)
        and weight_error <= 1e-6
        and padding_zero
        and dispositions_present
        and attribution_ok
    )
    return {
        "passed": passed,
        "accounting_rows": len(accounting),
        "expected_records": int(expected["record_count"]),
        "valid_contact_weight_sum": actual_weight,
        "expected_valid_contact_weight_sum": expected_weight,
        "valid_contact_weight_relative_error": weight_error,
        "padding_gradient_all_zero": padding_zero,
        "dispositions_complete": dispositions_present,
        "attribution_window_consistent": attribution_ok,
    }


def evaluate_base_resource(p95_seconds: float, rss_mib: float) -> dict[str, Any]:
    primary = rss_mib <= 384.0 and p95_seconds <= 12.0
    memory_tradeoff = 384.0 < rss_mib <= 512.0 and p95_seconds <= 9.0
    time_tradeoff = 12.0 < p95_seconds <= 20.0 and rss_mib <= 256.0
    allowed = primary or memory_tradeoff or time_tradeoff
    if primary:
        combination = "rss<=384MiB且p95<=12s"
    elif memory_tradeoff:
        combination = "384<rss<=512MiB且p95<=9s"
    elif time_tradeoff:
        combination = "12<p95<=20s且rss<=256MiB"
    else:
        combination = "不在允许的资源互换区间"
    return {"allowed": allowed, "combination": combination, "p95_seconds": p95_seconds, "rss_mib": rss_mib}


def evaluate_triple_resource(p95_seconds: float, rss_mib: float) -> dict[str, Any]:
    allowed = p95_seconds <= 42.0 and rss_mib <= 640.0
    return {
        "allowed": allowed,
        "combination": "p95<=42s且rss<=640MiB",
        "p95_seconds": p95_seconds,
        "rss_mib": rss_mib,
    }


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def run_acceptance(
    data_root: Path,
    out_root: Path,
    scales: Sequence[str],
    repeats: int,
    perf_repeats: int,
    rebuild_data: bool,
) -> dict[str, Any]:
    started_at = time.time()
    out_root.mkdir(parents=True, exist_ok=True)
    datasets = ensure_data(data_root, scales, rebuild_data)

    matrix: list[dict[str, Any]] = []
    cross_config: dict[str, Any] = {}
    performance: dict[str, Any] = {}
    overall_pass = True

    for scale in scales:
        dataset = datasets[scale]
        scale_runs = out_root / "runs" / scale
        scale_hashes: dict[str, dict[str, str]] = {}
        optimizer_hashes: dict[str, dict[str, str]] = {}

        for tier in TIERS:
            run_dir = scale_runs / tier["name"]
            command = [
                sys.executable,
                "-m",
                "haptic_train",
                "train",
                "--samples",
                str(dataset / "samples.tsv"),
                "--init",
                str(dataset / "initial_parameters.pt"),
                "--out",
                str(run_dir),
                "--reference",
                str(dataset / "reference"),
                *tier_cli_args(tier),
            ]
            process = run_command(command, timeout=1200)
            report = _load_json(run_dir / "run_report.json")
            if report is None:
                entry = {
                    "scale": scale,
                    "tier": tier["name"],
                    "returncode": process.returncode,
                    "stdout_tail": process.stdout[-2000:],
                    "stderr_tail": process.stderr[-4000:],
                    "passed": False,
                }
                matrix.append(entry)
                overall_pass = False
                continue

            comparison = report.get("comparison", {})
            checks = report.get("checks", {})
            csv_audit = audit_persisted_csv(run_dir, scale, data_root)
            tensor_metrics = comparison.get("tensors", {})
            max_mismatch = max(
                (int(metric.get("mismatch_count", 0)) for metric in tensor_metrics.values() if isinstance(metric, dict)),
                default=0,
            )
            max_relative = max(
                (float(metric.get("max_relative_error", 0.0)) for metric in tensor_metrics.values() if isinstance(metric, dict)),
                default=0.0,
            )
            entry = {
                "scale": scale,
                "tier": tier["name"],
                "returncode": process.returncode,
                "checks_passed": bool(checks.get("passed")),
                "comparison_passed": bool(comparison.get("passed", False)),
                "max_mismatch_elements": max_mismatch,
                "max_relative_error": max_relative,
                "core_seconds": report.get("timing", {}).get("core_seconds"),
                "process_rss_mib": report.get("timing", {}).get("process_max_rss_mib"),
                "window_count": report.get("summary", {}).get("window_count"),
                "csv_audit": csv_audit,
                "passed": bool(
                    checks.get("passed")
                    and comparison.get("passed")
                    and max_mismatch == 0
                    and csv_audit["passed"]
                ),
            }
            matrix.append(entry)
            overall_pass = overall_pass and entry["passed"]
            scale_hashes[tier["name"]] = report.get("tensor_hashes", {})
            optimizer_hashes[tier["name"]] = hash_npz_arrays(run_dir / "optimizer_state.npz")

        if scale_hashes:
            reference_hashes = next(iter(scale_hashes.values()))
            exact = all(scale_hashes[tier] == reference_hashes for tier in scale_hashes)
            optimizer_exact = all(
                optimizer_hashes[tier] == optimizer_hashes[next(iter(optimizer_hashes))]
                for tier in optimizer_hashes
            )
            cross_config[scale] = {
                "gradient_and_parameter_hash_exact": exact,
                "optimizer_state_hash_exact": optimizer_exact,
                "tier_count": len(scale_hashes),
            }
            overall_pass = overall_pass and exact and optimizer_exact

        if scale in {"base", "triple"}:
            perf_scale: list[dict[str, Any]] = []
            for tier in TIERS:
                perf_path = out_root / "perf" / scale / f"{tier['name']}.json"
                command = [
                    sys.executable,
                    "-m",
                    "haptic_train",
                    "benchmark",
                    "--samples",
                    str(dataset / "samples.tsv"),
                    "--init",
                    str(dataset / "initial_parameters.pt"),
                    "--repeats",
                    str(repeats if scale == "edge" else perf_repeats),
                    "--warmup",
                    "1",
                    "--out",
                    str(perf_path),
                    *tier_cli_args(tier),
                ]
                process = run_command(command, timeout=1200)
                bench = _load_json(perf_path)
                if bench is None:
                    perf_scale.append({"tier": tier["name"], "passed": False, "stderr_tail": process.stderr[-2000:]})
                    overall_pass = False
                    continue
                evaluator = evaluate_base_resource if scale == "base" else evaluate_triple_resource
                resource_result = evaluator(float(bench["p95_seconds"]), float(bench["max_rss_mib"]))
                perf_entry = {
                    "tier": tier["name"],
                    "p95_seconds": bench["p95_seconds"],
                    "max_seconds": bench["max_seconds"],
                    "mean_seconds": bench["mean_seconds"],
                    "max_rss_mib": bench["max_rss_mib"],
                    **resource_result,
                }
                perf_scale.append(perf_entry)
                overall_pass = overall_pass and resource_result["allowed"]
            performance[scale] = perf_scale

    report = {
        "format": "haptic-acceptance-report/1",
        "generated_at_epoch": time.time(),
        "elapsed_seconds": time.time() - started_at,
        "data_root": str(data_root),
        "out_root": str(out_root),
        "scales": list(scales),
        "tiers": [tier["name"] for tier in TIERS],
        "matrix": matrix,
        "cross_config": cross_config,
        "performance": performance,
        "passed": overall_pass,
    }
    report_path = out_root / "acceptance_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    _print_summary(report)
    return report


def _print_summary(report: dict[str, Any]) -> None:
    print("\n=== 触觉标记内核验收摘要 ===")
    for entry in report["matrix"]:
        if "checks_passed" not in entry:
            print(f"[FAIL] {entry['scale']}/{entry['tier']}: 无报告 {entry.get('stderr_tail', '')[-200:]}")
            continue
        print(
            f"[{'PASS' if entry['passed'] else 'FAIL'}] {entry['scale']:5s} {entry['tier']:32s} "
            f"relmax={entry['max_relative_error']:.2e} mismatch={entry['max_mismatch_elements']} "
            f"core={entry['core_seconds']:.3f}s rss={entry['process_rss_mib']:.1f}MiB"
        )
    for scale, cross in report["cross_config"].items():
        print(f"[{'PASS' if cross['gradient_and_parameter_hash_exact'] and cross['optimizer_state_hash_exact'] else 'FAIL'}] "
              f"cross-config {scale}: gradient_hash={cross['gradient_and_parameter_hash_exact']} optimizer_hash={cross['optimizer_state_hash_exact']}")
    for scale, entries in report["performance"].items():
        for entry in entries:
            print(
                f"[{'PASS' if entry.get('allowed') else 'FAIL'}] perf {scale:5s} {entry['tier']:32s} "
                f"p95={entry.get('p95_seconds', float('nan')):.3f}s rss={entry.get('rss_mib', float('nan')):.1f}MiB "
                f"{entry.get('combination', '')}"
            )
    print(f"OVERALL: {'PASS' if report['passed'] else 'FAIL'} -> {Path(report['out_root']) / 'acceptance_report.json'}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="运行触觉标记训练内核完整验收")
    parser.add_argument("--data-root", default="data")
    parser.add_argument("--out", default="artifacts/haptic-acceptance")
    parser.add_argument("--repeats", type=int, default=11)
    parser.add_argument("--perf-repeats", type=int, default=7)
    parser.add_argument("--scales", default="edge,base,triple")
    parser.add_argument("--rebuild-data", action="store_true")
    return parser


def main_from_args(args: argparse.Namespace) -> int:
    scales = [item.strip() for item in args.scales.split(",") if item.strip()]
    report = run_acceptance(
        Path(args.data_root),
        Path(args.out),
        scales,
        args.repeats,
        args.perf_repeats,
        args.rebuild_data,
    )
    return 0 if report["passed"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return main_from_args(args)


if __name__ == "__main__":
    raise SystemExit(main())
