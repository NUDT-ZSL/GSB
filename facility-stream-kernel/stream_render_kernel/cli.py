"""Command-line entry point for generation, runs, verification and benchmark."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

from .benchmark import run_benchmark
from .generator import (
    CAPACITY_SEED,
    DEFAULT_SEED,
    build_canonical_scenario,
    build_capacity_scenario,
)
from .kernel import CollectingSink, StreamingRenderKernel
from .records import write_json, write_run_records
from .verification import main as verification_main


def _run_scenario(args: argparse.Namespace) -> int:
    out_root = Path(args.out_root)
    if args.scenario in ("canonical", "both"):
        seed = args.seed if args.seed is not None else DEFAULT_SEED
        scenario = build_canonical_scenario(seed)
        sink = CollectingSink()
        kernel = StreamingRenderKernel(max_slots=16, sink=sink, record_curve=True)
        for event in scenario.events:
            kernel.process_event(event)
        kernel.close()
        paths = write_run_records(
            out_root / "canonical",
            scenario,
            kernel,
            {"cli_command": "run canonical", "cli_seed": seed},
        )
        print(f"canonical: {len(scenario.events)} events, {len(scenario.plans)} cancellations")
        print(f"records: {out_root / 'canonical'}")
        for name, path in paths.items():
            print(f"  {name}: {path}")

    if args.scenario in ("capacity", "both"):
        seed = args.capacity_seed if args.capacity_seed is not None else CAPACITY_SEED
        scenario = build_capacity_scenario(seed, max_slots=args.slots, call_count=args.calls)
        kernel = StreamingRenderKernel(max_slots=args.slots, record_curve=True)
        for event in scenario.events:
            kernel.process_event(event)
        kernel.close()
        paths = write_run_records(
            out_root / "capacity",
            scenario,
            kernel,
            {
                "cli_command": "run capacity",
                "cli_seed": seed,
                "cli_slots": args.slots,
                "cli_calls": args.calls,
            },
        )
        print(
            f"capacity: {len(scenario.events)} events, {len(kernel.accounts)} calls, "
            f"{len(kernel.admissions)} admissions, {len(kernel.releases)} releases"
        )
        print(f"records: {out_root / 'capacity'}")
        for name, path in paths.items():
            print(f"  {name}: {path}")
    return 0


def _run_benchmark(args: argparse.Namespace) -> int:
    result = run_benchmark(
        fragment_count=args.fragments,
        seed=args.seed,
        call_count=args.calls,
        max_slots=args.slots,
    )
    output = Path(args.output)
    write_json(output, result)
    print(
        "benchmark: "
        f"{result['processed_fragment_events']} fragments, "
        f"{result['throughput_fragments_per_second']:.1f} fps, "
        f"max {result['max_single_fragment_process_ms']:.3f} ms, "
        f"RSS {result['peak_rss_mib']:.1f} MiB, "
        f"pass={result['all_thresholds_passed']}"
    )
    print(f"output: {output}")
    if args.strict and not result["all_thresholds_passed"]:
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m stream_render_kernel",
        description="Facility-service streaming tool-call incremental render kernel",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="generate and persist a deterministic scenario")
    run_parser.add_argument(
        "--scenario", choices=("canonical", "capacity", "both"), default="both"
    )
    run_parser.add_argument("--seed", type=int, default=None, help="canonical integer seed")
    run_parser.add_argument("--capacity-seed", type=int, default=None, help="capacity integer seed")
    run_parser.add_argument("--slots", type=int, default=8)
    run_parser.add_argument("--calls", type=int, default=48)
    run_parser.add_argument("--out-root", type=str, default="records/cli-run")
    run_parser.set_defaults(func=_run_scenario)

    verify_parser = subparsers.add_parser("verify", help="run all acceptance checks and write report")
    verify_parser.set_defaults(func=lambda _args: verification_main())

    benchmark_parser = subparsers.add_parser("benchmark", help="run the 200k+ fragment benchmark")
    benchmark_parser.add_argument("--fragments", type=int, default=220_000)
    benchmark_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    benchmark_parser.add_argument("--calls", type=int, default=8)
    benchmark_parser.add_argument("--slots", type=int, default=8)
    benchmark_parser.add_argument("--output", type=str, default="records/benchmark/benchmark.json")
    benchmark_parser.add_argument("--strict", action="store_true")
    benchmark_parser.set_defaults(func=_run_benchmark)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
