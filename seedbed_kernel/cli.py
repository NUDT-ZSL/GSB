"""Command line interface for the adaptive seedbed compression kernel."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from .generator import SCENARIOS, generate_dataset
from .incremental import run_incremental
from .kernel import run_kernel
from .models import Dataset, KernelConfig
from .persistence import persist_run, read_history, read_json, write_json


def _positive_float(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("value must be positive")
    return value


def _non_negative_float(text: str) -> float:
    value = float(text)
    if value < 0:
        raise argparse.ArgumentTypeError("value must not be negative")
    return value


def _positive_int(text: str) -> int:
    value = int(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("value must be positive")
    return value


def _comma_ints(text: str) -> tuple[int, ...]:
    values = tuple(int(item.strip()) for item in text.split(",") if item.strip())
    if not values or any(value <= 0 for value in values):
        raise argparse.ArgumentTypeError("provide positive comma-separated integers")
    return values


def _comma_names(text: str) -> tuple[str, ...]:
    values = tuple(item.strip() for item in text.split(",") if item.strip())
    if not values:
        raise argparse.ArgumentTypeError("provide comma-separated algorithm names")
    return values


def _add_kernel_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--bandwidth-mbps",
        type=_positive_float,
        default=20.0,
        help="simulated link bandwidth in megabits per second",
    )
    parser.add_argument(
        "--cpu-budget-ms",
        type=_non_negative_float,
        default=5000.0,
        help="CPU budget for the compressed execution pipeline",
    )
    parser.add_argument(
        "--min-compression-ratio",
        type=_non_negative_float,
        default=1.0,
        help="minimum per-partition and overall compression ratio",
    )
    parser.add_argument(
        "--min-throughput-rps",
        type=_non_negative_float,
        default=0.0,
        help="minimum network-effective throughput in records/second",
    )
    parser.add_argument(
        "--sample-rows",
        type=_positive_int,
        default=512,
        help="maximum rows sampled per partition",
    )
    parser.add_argument(
        "--block-sizes",
        type=_comma_ints,
        default=(4096, 8192, 16384, 32768),
        help="candidate block sizes in bytes",
    )
    parser.add_argument(
        "--algorithms",
        type=_comma_names,
        default=("store", "zlib-1", "zlib-6", "zlib-9", "bz2-9", "lzma-6"),
        help="candidate codecs",
    )


def _config_from_args(args: argparse.Namespace) -> KernelConfig:
    return KernelConfig(
        bandwidth_mbps=args.bandwidth_mbps,
        cpu_budget_ms=args.cpu_budget_ms,
        min_compression_ratio=args.min_compression_ratio,
        min_throughput_rps=args.min_throughput_rps,
        sample_max_rows=args.sample_rows,
        block_sizes=args.block_sizes,
        algorithms=args.algorithms,
    )


def _summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": report["run_id"],
        "passed": report["passed"],
        "records": report["input"]["record_count"],
        "partitions": len(report["partitions"]),
        "consistency": {
            "passed": report["consistency"]["passed"],
            "groups_checked": report["consistency"]["group_rows_checked"],
            "mismatches": report["consistency"]["mismatch_count"],
        },
        "compression_ratio": report["throughput"]["compression_ratio"],
        "effective_throughput_records_per_second": report["throughput"][
            "effective_throughput_records_per_second"
        ],
        "cpu_ms": report["budget"]["pipeline_cpu_ms"],
        "cpu_budget_ms": report["budget"]["cpu_budget_ms"],
        "cpu_budget_met": report["budget"]["within_budget"],
        "unmet_partitions": report["budget"]["unmet_partitions"],
    }


def _cmd_generate(args: argparse.Namespace) -> int:
    dataset = generate_dataset(
        seed=args.seed,
        scenario=args.scenario,
        pools=args.pools,
        records_per_pool=args.records_per_pool,
        window_seconds=args.window_seconds,
        append_batches=args.append_batches,
        missing_rate=args.missing_rate,
    )
    output = Path(args.output)
    write_json(output, dataset.to_dict())
    print(
        json.dumps(
            {
                "output": str(output),
                "seed": dataset.seed,
                "scenario": dataset.scenario,
                "records": len(dataset.records),
                "append_batches": len(dataset.append_batches),
                "append_records": sum(
                    len(batch.records) for batch in dataset.append_batches
                ),
                "profiles": dataset.profiles,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    dataset = Dataset.from_dict(read_json(args.input))
    config = _config_from_args(args)
    report = run_kernel(dataset, config)
    persist_run(report, args.output_dir)
    summary = _summary(report)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.fail_on_check and not summary["passed"]:
        return 1
    return 0


def _cmd_incremental(args: argparse.Namespace) -> int:
    dataset = Dataset.from_dict(read_json(args.input))
    config = _config_from_args(args)
    if args.all_batches:
        indices = None
    elif args.batch_index:
        indices = list(args.batch_index)
    else:
        indices = [0]
    report = run_incremental(dataset, config, batch_indices=indices)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "incremental_report.json", report)
    summary = {
        "run_id": report["run_id"],
        "passed": report["passed"],
        "selected_batch_indices": report["selected_batch_indices"],
        "batches": [
            {
                "batch_id": item["batch_id"],
                "affected_partition_ids": item["affected_partition_ids"],
                "aggregate_passed": item["aggregate_comparison"]["passed"],
                "plan_matched": item["plan_comparison"]["matched"],
                "plan_differences": item["plan_comparison"][
                    "difference_count"
                ],
                "incremental_record_count": item["incremental_work"][
                    "record_count"
                ],
            }
            for item in report["batches"]
        ],
    }
    write_json(output_dir / "incremental_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.fail_on_check and not summary["passed"]:
        return 1
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    history = read_history(args.output_dir)
    payload = {
        "history_runs": len(history),
        "runs": [
            {
                "run_id": item.get("run_id"),
                "recorded_at": item.get("recorded_at"),
                "passed": item.get("passed"),
                "compression_ratio": item.get("throughput", {}).get(
                    "compression_ratio"
                ),
                "cpu_ms": item.get("budget", {}).get("pipeline_cpu_ms"),
            }
            for item in history
        ],
    }
    latest = Path(args.output_dir) / "latest_summary.json"
    if latest.exists():
        payload["latest_diagnosis"] = read_json(latest).get("diagnosis")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    dataset = generate_dataset(
        seed=args.seed,
        scenario=args.scenario,
        pools=args.pools,
        records_per_pool=args.records_per_pool,
        window_seconds=args.window_seconds,
        append_batches=args.append_batches,
    )
    root = Path(args.output_dir)
    write_json(root / "sample_data.json", dataset.to_dict())
    config = _config_from_args(args)
    full = run_kernel(dataset, config)
    persist_run(full, root / "full")
    incremental = run_incremental(dataset, config)
    (root / "incremental").mkdir(parents=True, exist_ok=True)
    write_json(root / "incremental" / "incremental_report.json", incremental)
    summary = {
        "sample": str(root / "sample_data.json"),
        "full": _summary(full),
        "incremental": {
            "passed": incremental["passed"],
            "batches": [
                {
                    "batch_id": item["batch_id"],
                    "affected_partitions": len(
                        item["affected_partition_ids"]
                    ),
                    "aggregates_match": item["aggregate_comparison"][
                        "passed"
                    ],
                    "plans_match": item["plan_comparison"]["matched"],
                }
                for item in incremental["batches"]
            ],
        },
    }
    write_json(root / "demo_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.fail_on_check and (
        not summary["full"]["passed"] or not summary["incremental"]["passed"]
    ):
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="seedbed-kernel",
        description=(
            "Adaptive block-compression kernel for seedbed telemetry with a "
            "lossless uncompressed reference and deterministic sample data."
        ),
    )
    parser.add_argument("--version", action="version", version="%(prog)s 1.0.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="write a deterministic monitoring dataset"
    )
    generate.add_argument("--seed", type=int, default=20_261_202)
    generate.add_argument("--scenario", choices=SCENARIOS, default="mixed")
    generate.add_argument("--pools", type=_positive_int, default=6)
    generate.add_argument(
        "--records-per-pool", type=_positive_int, default=80
    )
    generate.add_argument(
        "--window-seconds", type=_positive_int, default=600
    )
    generate.add_argument("--append-batches", type=int, default=2)
    generate.add_argument(
        "--missing-rate",
        type=float,
        default=0.22,
        help="missing-value probability for the missing-value profile",
    )
    generate.add_argument(
        "--output", default="artifacts/sample_data.json"
    )
    generate.set_defaults(handler=_cmd_generate)

    run = subparsers.add_parser(
        "run", help="run a full compressed query and reference check"
    )
    run.add_argument("--input", required=True)
    run.add_argument("--output-dir", default="artifacts/run")
    run.add_argument("--fail-on-check", action="store_true")
    _add_kernel_options(run)
    run.set_defaults(handler=_cmd_run)

    incremental = subparsers.add_parser(
        "incremental",
        help="apply append/retransmission batches and compare with full recompute",
    )
    incremental.add_argument("--input", required=True)
    incremental.add_argument("--output-dir", default="artifacts/incremental")
    incremental.add_argument(
        "--batch-index",
        type=int,
        action="append",
        help="batch index to apply; repeat for multiple batches",
    )
    incremental.add_argument(
        "--all-batches",
        action="store_true",
        help="apply all batches in order",
    )
    incremental.add_argument("--fail-on-check", action="store_true")
    _add_kernel_options(incremental)
    incremental.set_defaults(handler=_cmd_incremental)

    history = subparsers.add_parser(
        "history", help="show persisted run summaries and latest diagnosis"
    )
    history.add_argument("--output-dir", default="artifacts/run")
    history.set_defaults(handler=_cmd_history)

    demo = subparsers.add_parser(
        "demo",
        help="generate data, run full/reference checks and apply append batches",
    )
    demo.add_argument("--output-dir", default="artifacts/demo")
    demo.add_argument("--seed", type=int, default=20_261_202)
    demo.add_argument("--scenario", choices=SCENARIOS, default="mixed")
    demo.add_argument("--pools", type=_positive_int, default=6)
    demo.add_argument(
        "--records-per-pool", type=_positive_int, default=80
    )
    demo.add_argument(
        "--window-seconds", type=_positive_int, default=600
    )
    demo.add_argument("--append-batches", type=int, default=2)
    demo.add_argument("--fail-on-check", action="store_true")
    _add_kernel_options(demo)
    demo.set_defaults(handler=_cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
