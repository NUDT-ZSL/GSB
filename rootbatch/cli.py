"""RootBatch 命令行：generate / reference / run / benchmark / acceptance。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .errors import RootBatchError


def _print_verdict_summary(result) -> None:
    verdict = result.verdict
    counts = verdict["counts"]
    alignment = verdict["alignment"]
    print(
        f"decision={verdict['decision']} batch={verdict['batch_id']} "
        f"raw={counts['raw_report_rows']} unique={counts['unique_sequence_ids']} "
        f"dup_rows={counts['duplicate_report_occurrences']} windows={counts['window_count']} "
        f"deferred={counts['deferred_sequence_count']} "
        f"zero_valid={counts['zero_valid_sequence_count']} "
        f"single={counts['single_observation_sequence_count']}"
    )
    print(
        f"class_agreement={alignment['agreement']:.6f} "
        f"mismatches={alignment['class_mismatch_count']} "
        f"max_prob_rel={alignment['max_prob_rel_err']:.3e} "
        f"max_position_rel={alignment['max_position_rel_err']:.3e} "
        f"max_window_rel={alignment['max_window_weight_rel_err']:.3e}"
    )
    print(
        "gates=" + ",".join(
            f"{name}:{'OK' if passed else 'FAIL'}" for name, passed in alignment["gates"].items()
        )
    )
    print(
        f"rewindow_items={verdict['two_tier_answer']['rewindow_item_count']} "
        f"requery_tickets={verdict['two_tier_answer']['requery_ticket_count']} "
        f"unlocatable={verdict['two_tier_answer']['unlocatable_item_count']}"
    )
    if result.written:
        print(f"outputs: {result.out_dir}")


def cmd_generate(args: argparse.Namespace) -> int:
    from .generate import main as generate_main

    return generate_main(["--out", args.out, "--seed", str(args.seed)])


def cmd_reference(args: argparse.Namespace) -> int:
    from .reference import build_reference

    meta = build_reference(args.sequences, args.bundle, args.out)
    print(
        f"reference written: {args.out} unique={meta['unique_sequence_count']} "
        f"position_rows={meta['position_weight_row_count']}"
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from .pipeline import run_batch

    result = run_batch(
        sequences_path=args.sequences,
        bundle_path=args.bundle,
        reference_path=args.reference,
        out_dir=args.out,
        budget=args.budget,
        max_windows=args.max_windows,
        pad_value=args.pad_value,
        input_order=args.input_order,
        order_seed=args.order_seed,
        batch_id=args.batch_id,
        batch_date=args.batch_date,
        threads=args.threads,
    )
    _print_verdict_summary(result)
    if args.strict_gates and not result.report.passed:
        failed = [name for name, ok in result.report.gates.items() if not ok]
        print(f"strict-gates failed: {failed}", file=sys.stderr)
        return 3
    return 0


def cmd_benchmark(args: argparse.Namespace) -> int:
    from .benchmark import run_benchmark, write_benchmark_report

    report = run_benchmark(
        args.sequences,
        args.bundle,
        budget=args.budget,
        pad_value=args.pad_value,
        rounds=args.rounds,
        iters=args.iters,
        warmup=args.warmup,
        threads=args.threads,
    )
    out_path = write_benchmark_report(report, args.out)
    print(
        f"packed_median={report['packed_median_seconds']:.4f}s "
        f"sequential_median={report['sequential_median_seconds']:.4f}s "
        f"ratio={report['time_ratio_packed_over_sequential']:.3f} "
        f"rss_mib={report['process_max_rss_mib']:.1f} -> {out_path}"
    )
    return 0


def cmd_acceptance(args: argparse.Namespace) -> int:
    from .acceptance import run_acceptance

    report = run_acceptance(
        data_root=args.data_root,
        out_dir=args.out,
        perf_rounds=args.perf_rounds,
        perf_iters=args.perf_iters,
        skip_perf=args.skip_perf,
        skip_tests=args.skip_tests,
    )
    print(f"acceptance passed={report['passed']} report={args.out}/acceptance_report.json")
    return 0 if report["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m rootbatch",
        description="根系生长序列长度预算打包判别内核",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="生成 edge/base/triple 确定性数据、模型束与参照")
    gen.add_argument("--out", default="data")
    gen.add_argument("--seed", type=int, default=20261211)
    gen.set_defaults(func=cmd_generate)

    ref = sub.add_parser("reference", help="用逐条独立 NumPy 前向生成参照目录")
    ref.add_argument("--sequences", required=True)
    ref.add_argument("--bundle", required=True)
    ref.add_argument("--out", required=True)
    ref.set_defaults(func=cmd_reference)

    run = sub.add_parser("run", help="打包判别单档批次并写出全部交付物")
    run.add_argument("--sequences", required=True)
    run.add_argument("--bundle", required=True)
    run.add_argument("--reference", default=None, help="参照目录或 predictions.jsonl；缺省用内置 NumPy  oracle")
    run.add_argument("--out", required=True)
    run.add_argument("--budget", type=int, default=192, help="每窗口有效位置总长度预算")
    run.add_argument("--max-windows", type=int, default=0, help="窗口数上限；0 表示不限")
    run.add_argument("--pad-value", type=float, default=0.0, help="窗口填充分量取值（不参与计算）")
    run.add_argument("--input-order", choices=("source", "shuffle", "reverse"), default="source")
    run.add_argument("--order-seed", type=int, default=20261211)
    run.add_argument("--batch-id", default="BATCH-DAILY")
    run.add_argument("--batch-date", default="2026-12-10")
    run.add_argument("--threads", type=int, default=4)
    run.add_argument("--strict-gates", action="store_true", help="对齐闸门失败时退出码 3")
    run.set_defaults(func=cmd_run)

    bench = sub.add_parser("benchmark", help="测量打包批算 vs 逐条顺序耗时与峰值 RSS")
    bench.add_argument("--sequences", required=True)
    bench.add_argument("--bundle", required=True)
    bench.add_argument("--out", default="artifacts/benchmark.json")
    bench.add_argument("--budget", type=int, default=192)
    bench.add_argument("--pad-value", type=float, default=0.0)
    bench.add_argument("--rounds", type=int, default=5)
    bench.add_argument("--iters", type=int, default=10)
    bench.add_argument("--warmup", type=int, default=1)
    bench.add_argument("--threads", type=int, default=4)
    bench.set_defaults(func=cmd_benchmark)

    acc = sub.add_parser("acceptance", help="运行全矩阵验收并写 acceptance_report.json")
    acc.add_argument("--data-root", default="data")
    acc.add_argument("--out", default="artifacts/rootbatch-acceptance")
    acc.add_argument("--perf-rounds", type=int, default=5)
    acc.add_argument("--perf-iters", type=int, default=10)
    acc.add_argument("--skip-perf", action="store_true")
    acc.add_argument("--skip-tests", action="store_true")
    acc.set_defaults(func=cmd_acceptance)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except RootBatchError as exc:
        print(f"[rootbatch] 错误: {exc}", file=sys.stderr)
        return exc.exit_code
    except FileNotFoundError as exc:
        print(f"[rootbatch] 文件缺失: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
