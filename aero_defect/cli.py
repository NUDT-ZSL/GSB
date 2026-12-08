from __future__ import annotations

import argparse
import json
from pathlib import Path

from .acceptance import run_acceptance
from .audit import write_audit
from .benchmark import run_fallback_time_drill, run_memory_benchmark, run_time_benchmark
from .config import RunConfig
from .diagnostics import run_diagnosis
from .generator import make_dataset
from .inference import run_inference, run_padding_sweep
from .model import make_model
from .reference import ReferenceScorer
from .weights import build_weights


def _config_from_args(args: argparse.Namespace, **overrides) -> RunConfig:
    data = {
        "seed": args.seed,
        "weight_seed": args.weight_seed,
        "n_parts": args.n_parts,
        "max_tiles": args.max_tiles,
        "tile_size": args.tile_size,
        "micro_batch_size": args.micro_batch,
        "order": args.order,
        "shuffle_seed": args.shuffle_seed,
        "tolerance": args.tolerance,
        "norm_mode": args.norm_mode,
        "pooling": args.pooling,
        "fallback": args.fallback,
        "pad_fill": args.pad_fill,
        "scenario": args.scenario,
    }
    data.update(overrides)
    return RunConfig(**data)


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--weight-seed", type=int, default=4107)
    parser.add_argument("--n-parts", type=int, default=128)
    parser.add_argument("--max-tiles", type=int, default=12)
    parser.add_argument("--tile-size", type=int, default=12)
    parser.add_argument("--micro-batch", type=int, default=16)
    parser.add_argument("--order", choices=["original", "shuffle"], default="original")
    parser.add_argument("--shuffle-seed", type=int, default=9001)
    parser.add_argument("--tolerance", type=float, default=1e-4)
    parser.add_argument("--norm-mode", choices=["eval", "batch"], default="eval")
    parser.add_argument("--pooling", choices=["masked", "mean"], default="masked")
    parser.add_argument("--fallback", choices=["none", "surgical"], default="surgical")
    parser.add_argument("--pad-fill", choices=["zeros", "noise", "extreme"], default="zeros")
    parser.add_argument("--scenario", choices=["normal", "duplicate_extreme"], default="normal")


def _print(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def cmd_run(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    samples = make_dataset(config)
    weights = build_weights(config.weight_seed)
    result = run_inference(samples, config, weights=weights, compare_reference=True)
    audit = write_audit(result, args.out, samples=samples, extra={"command": "run"})
    _print(
        {
            "run_id": Path(audit["run_dir"]).name,
            "config": config.to_dict(),
            "summary": result.summary,
            "audit": audit,
        }
    )
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    report = run_acceptance(
        report_root=args.out,
        audit_root=args.audit_root,
        n_parts=args.n_parts,
        performance_parts=args.performance_parts,
        time_rounds=args.rounds,
        memory_rounds=args.memory_rounds,
    )
    _print({"overall": report["overall"], "report": str(Path(args.out) / "acceptance_report.json")})
    return 0 if report["overall"]["all_pass"] else 1


def cmd_diagnose(args: argparse.Namespace) -> int:
    config = _config_from_args(args, n_parts=args.n_parts)
    report = run_diagnosis(config)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "diagnosis_report.json").open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    _print(
        {
            "attribution": report["attribution"],
            "conclusion": report["conclusion"],
            "report": str(out / "diagnosis_report.json"),
        }
    )
    return 0


def cmd_benchmark(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    time_result = run_time_benchmark(config, rounds=args.rounds, warmup=1)
    memory_result = run_memory_benchmark(config, rounds=args.memory_rounds)
    drill = run_fallback_time_drill(config, rounds=args.rounds)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    payload = {
        "config": config.to_dict(),
        "time": time_result,
        "memory": memory_result,
        "fallback_drill": drill,
        "both_bounds_together": (
            time_result["time_pass"]
            and memory_result["memory_pass"]
            and time_result["alignment_pass"]
        ),
    }
    with (out / "benchmark_report.json").open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    _print(payload)
    return 0 if payload["both_bounds_together"] else 1


def cmd_padding(args: argparse.Namespace) -> int:
    config = _config_from_args(args, pad_fill=args.pad_fill)
    samples = make_dataset(config)
    target = min(samples, key=lambda sample: (sample.n_tiles, sample.serial))
    weights = build_weights(config.weight_seed)
    sweep = run_padding_sweep(
        target,
        config,
        model=make_model(weights),
        reference=ReferenceScorer(weights),
        pad_lengths=range(0, config.max_tiles - target.n_tiles + 1),
    )
    _print({key: value for key, value in sweep.items() if key != "rows"})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aero-defect",
        description="Batch-invariant aircraft-part defect scoring with per-serial audit.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run one arrangement and write an audit")
    _add_common(run)
    run.add_argument("--out", default="audit/runs")
    run.set_defaults(func=cmd_run)

    verify = sub.add_parser("verify", help="run the full acceptance suite")
    verify.add_argument("--n-parts", type=int, default=128)
    verify.add_argument("--performance-parts", type=int, default=1024)
    verify.add_argument("--rounds", type=int, default=7)
    verify.add_argument("--memory-rounds", type=int, default=3)
    verify.add_argument("--out", default="reports")
    verify.add_argument("--audit-root", default="audit/acceptance")
    verify.set_defaults(func=cmd_verify)

    diagnose = sub.add_parser("diagnose", help="attribute batch-dependent drift to a stage")
    _add_common(diagnose)
    diagnose.add_argument("--out", default="reports")
    diagnose.set_defaults(func=cmd_diagnose)

    bench = sub.add_parser("benchmark", help="time and peak-memory benchmark")
    _add_common(bench)
    bench.add_argument("--rounds", type=int, default=7)
    bench.add_argument("--memory-rounds", type=int, default=3)
    bench.add_argument("--out", default="reports")
    bench.set_defaults(func=cmd_benchmark)

    padding = sub.add_parser("padding", help="pad-length contrast for one short sample")
    _add_common(padding)
    padding.set_defaults(func=cmd_padding)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

