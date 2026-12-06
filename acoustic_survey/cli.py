from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .generator import generate_dataset
from .pipeline import DEFAULT_CONFIG, load_config, run_pipeline
from .report import write_markdown_report
from .utils import REPO_ROOT
from .verify import run_acceptance


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="多测点工地声环境调查、节拍网格与方位规律分析")
    subparsers = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=str(DEFAULT_CONFIG), help="调查配置 JSON")

    generate_parser = subparsers.add_parser("generate", parents=[common], help="生成固定种子多测点数据")
    generate_parser.add_argument("--output", default=str(REPO_ROOT / "data"), help="数据输出目录")
    generate_parser.add_argument("--seed", type=int, default=None, help="覆盖配置中的随机种子")

    run_parser = subparsers.add_parser("run", parents=[common], help="运行全流程分析")
    run_parser.add_argument("--data", default=str(REPO_ROOT / "data"), help="数据目录")
    run_parser.add_argument("--output", default=str(REPO_ROOT / "outputs"), help="结果输出目录")

    verify_parser = subparsers.add_parser("verify", parents=[common], help="运行真值与复现验收")
    verify_parser.add_argument("--data", default=str(REPO_ROOT / "data"), help="数据目录")
    verify_parser.add_argument("--output", default=str(REPO_ROOT / "outputs"), help="结果输出目录")
    verify_parser.add_argument("--work", default=str(REPO_ROOT / "work" / "acceptance"), help="验收复现工作目录")

    all_parser = subparsers.add_parser("all", parents=[common], help="生成、分析并验收")
    all_parser.add_argument("--data", default=str(REPO_ROOT / "data"))
    all_parser.add_argument("--output", default=str(REPO_ROOT / "outputs"))
    all_parser.add_argument("--work", default=str(REPO_ROOT / "work" / "acceptance"))
    all_parser.add_argument("--seed", type=int, default=None)
    all_parser.add_argument("--skip-generate", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_config(args.config)

    if args.command == "generate":
        truth = generate_dataset(config, args.output, seed=args.seed)
        print(f"[generate] seed={truth['seed']} events={len(truth['events'])} output={args.output}")
        return 0

    if args.command == "run":
        result = run_pipeline(args.data, args.output, config=config)
        summary = result["pipeline_result"]
        printable = {key: value for key, value in summary.items() if key not in {"data_dir", "output_dir"}}
        print("[run] " + ", ".join(f"{key}={value}" for key, value in printable.items()))
        return 0

    if args.command == "verify":
        acceptance = run_acceptance(config, args.data, args.output, args.work)
        print(f"[verify] {acceptance['passed_count']}/{acceptance['check_count']} passed; overall={'PASS' if acceptance['passed'] else 'FAIL'}")
        for check in acceptance["checks"]:
            print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['check_id']}: {check['detail']}")
        return 0 if acceptance["passed"] else 1

    if args.command == "all":
        if not args.skip_generate:
            truth = generate_dataset(config, args.data, seed=args.seed)
            print(f"[generate] seed={truth['seed']} events={len(truth['events'])}")
        result = run_pipeline(args.data, args.output, config=config)
        print(
            "[run] timeline_events={timeline_event_count} beat={selected_beat_period_s} "
            "residual={grid_residual_rms_s}".format(**result["pipeline_result"])
        )
        acceptance = run_acceptance(config, args.data, args.output, args.work, rewrite_report=False)
        context = dict(result["context"])
        context["acceptance"] = acceptance
        write_markdown_report(args.output, context)
        print(f"[verify] {acceptance['passed_count']}/{acceptance['check_count']} passed; overall={'PASS' if acceptance['passed'] else 'FAIL'}")
        for check in acceptance["checks"]:
            print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['check_id']}: {check['detail']}")
        return 0 if acceptance["passed"] else 1

    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
