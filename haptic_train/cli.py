from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from pathlib import Path
from typing import Sequence

import numpy as np

from .audit import audit_result
from .compare import compare_training_result
from .errors import HapticKernelError
from .generate import generate_datasets
from .outputs import write_training_outputs
from .parameters import load_parameter_bundle
from .reference import build_reference
from .schedule import TrainConfig
from .schema import parse_samples
from .kernel import run_training


def current_rss_mib() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _add_train_options(parser: argparse.ArgumentParser, *, include_out: bool = True) -> None:
    parser.add_argument("--samples", required=True, help="UTF-8 制表分隔样本文件")
    parser.add_argument("--init", required=True, help="初始参数与优化器初态文件或目录")
    if include_out:
        parser.add_argument("--out", required=True, help="训练结果输出目录")
    parser.add_argument("--reference", default=None, help="整批一次参考结果目录或 NPZ/PT 文件")
    parser.add_argument("--microbatch-size", type=int, default=16)
    parser.add_argument("--accumulation-window-records", type=int, default=64)
    parser.add_argument("--order", default="shuffle", choices=("source", "shuffle", "reverse", "collection_order"))
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--write-outputs", action=argparse.BooleanOptionalAction, default=True)


def cmd_train(args: argparse.Namespace) -> int:
    try:
        bundle = load_parameter_bundle(args.init)
        parse_started = time.perf_counter()
        records = parse_samples(
            args.samples,
            vocab_size=bundle.vocab_size,
            num_classes=bundle.num_classes,
        )
        parse_seconds = time.perf_counter() - parse_started

        config = TrainConfig(
            microbatch_size=args.microbatch_size,
            accumulation_window_records=args.accumulation_window_records,
            order=args.order,
            seed=args.seed,
        )
        train_started = time.perf_counter()
        result = run_training(records, bundle, config)
        train_seconds = time.perf_counter() - train_started

        checks = audit_result(records, bundle, result)
        comparison = {}
        if args.reference:
            comparison = compare_training_result(result, args.reference)

        timing = {
            "parse_seconds": parse_seconds,
            "training_update_seconds": train_seconds,
            "core_seconds": parse_seconds + train_seconds,
            "process_max_rss_mib": current_rss_mib(),
        }

        report_path = None
        if args.write_outputs:
            report_path = write_training_outputs(
                args.out,
                result,
                records,
                comparison=comparison,
                timing=timing,
                checks=checks,
            )

        summary = {
            "report": str(report_path) if report_path else None,
            "checks_passed": checks["passed"],
            "comparison_passed": comparison.get("passed", None) if comparison else None,
            "timing": timing,
            "record_count": len(records),
            "window_count": result.summary["window_count"],
            "tensor_hashes": result.tensor_hashes,
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))

        if not checks["passed"]:
            print("训练账目审计未通过：" + "; ".join(checks["violations"]), file=sys.stderr)
            return 3
        if comparison and not comparison.get("passed"):
            print("与整批一次参考结果的数值比对未通过", file=sys.stderr)
            return 4
        return 0
    except HapticKernelError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


def cmd_benchmark(args: argparse.Namespace) -> int:
    try:
        bundle = load_parameter_bundle(args.init)
        config = TrainConfig(
            microbatch_size=args.microbatch_size,
            accumulation_window_records=args.accumulation_window_records,
            order=args.order,
            seed=args.seed,
        )
        times: list[float] = []
        for iteration in range(args.warmup + args.repeats):
            started = time.perf_counter()
            records = parse_samples(
                args.samples,
                vocab_size=bundle.vocab_size,
                num_classes=bundle.num_classes,
            )
            result = run_training(records, bundle, config)
            elapsed = time.perf_counter() - started
            if iteration >= args.warmup:
                times.append(elapsed)
            del result

        p95 = float(np.percentile(np.asarray(times), 95))
        report = {
            "command": "benchmark",
            "samples": str(Path(args.samples).resolve()),
            "config": {
                "microbatch_size": config.microbatch_size,
                "accumulation_window_records": config.accumulation_window_records,
                "order": config.order,
                "seed": config.seed,
            },
            "repeats": args.repeats,
            "warmup": args.warmup,
            "times_seconds": times,
            "p95_seconds": p95,
            "min_seconds": min(times),
            "mean_seconds": float(np.mean(times)),
            "max_seconds": max(times),
            "max_rss_mib": current_rss_mib(),
        }
        output = Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except HapticKernelError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


def cmd_generate(args: argparse.Namespace) -> int:
    paths = generate_datasets(args.out)
    for name, path in paths.items():
        print(f"{name}: {path}")
    return 0


def cmd_reference(args: argparse.Namespace) -> int:
    report = build_reference(args.dataset, init_path=args.init, output_dir=args.out)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m haptic_train",
        description="触觉标记窄微批次训练内核与整批等价核验",
    )
    subparsers = parser.add_subparsers(dest="command")

    train_parser = subparsers.add_parser("train", help="运行一档窄微批次训练并输出账目")
    _add_train_options(train_parser)
    train_parser.set_defaults(func=cmd_train)

    benchmark_parser = subparsers.add_parser("benchmark", help="重复测量从读样本到更新完成的耗时")
    _add_train_options(benchmark_parser, include_out=False)
    benchmark_parser.add_argument("--repeats", type=int, default=11)
    benchmark_parser.add_argument("--warmup", type=int, default=1)
    benchmark_parser.add_argument("--out", default="haptic-benchmark.json")
    benchmark_parser.set_defaults(func=cmd_benchmark)

    generate_parser = subparsers.add_parser("generate", help="生成自包含基准与三倍语料")
    generate_parser.add_argument("--out", default="data")
    generate_parser.set_defaults(func=cmd_generate)

    reference_parser = subparsers.add_parser("reference", help="生成整批一次 PyTorch 参考结果")
    reference_parser.add_argument("dataset")
    reference_parser.add_argument("--init", default=None)
    reference_parser.add_argument("--out", default=None)
    reference_parser.set_defaults(func=cmd_reference)

    acceptance_parser = subparsers.add_parser("acceptance", help="运行完整档位与资源验收")
    acceptance_parser.add_argument("--data-root", default="data")
    acceptance_parser.add_argument("--out", default="artifacts/haptic-acceptance")
    acceptance_parser.add_argument("--repeats", type=int, default=11)
    acceptance_parser.add_argument("--perf-repeats", type=int, default=7)
    acceptance_parser.add_argument("--scales", default="edge,base,triple")
    acceptance_parser.add_argument("--rebuild-data", action="store_true")
    acceptance_parser.set_defaults(func=lambda args: __import__("haptic_train.acceptance", fromlist=["main"]).main_from_args(args))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help(sys.stderr)
        return 2
    return args.func(args)
