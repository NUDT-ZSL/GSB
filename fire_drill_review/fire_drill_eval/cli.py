from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .consistency import run_consistency_check
from .errors import FireDrillError
from .pipeline import run_all, run_generation, run_process


def _add_common_output(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--output-dir", required=True, help="本次运行的输出目录")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m fire_drill_eval",
        description="确定性多通道消防演练录音生成、事件检测、方位解算、预案匹配与考评持久化",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="按固定种子生成多通道 WAV 与真值标注")
    generate.add_argument("--sample-config", required=True)
    _add_common_output(generate)

    process = subparsers.add_parser("process", help="对已有录音和标注运行处理链")
    process.add_argument("--audio", default=None)
    process.add_argument("--ground-truth", default=None)
    process.add_argument("--plan-config", required=True)
    process.add_argument("--sample-config", default=None)
    _add_common_output(process)

    run_all_parser = subparsers.add_parser("run-all", help="生成后立即运行完整处理链")
    run_all_parser.add_argument("--sample-config", required=True)
    run_all_parser.add_argument("--plan-config", required=True)
    _add_common_output(run_all_parser)

    selftest = subparsers.add_parser("selftest", help="运行确定性、遗漏、越序和配置校验验收")
    selftest.add_argument("--output-root", default="outputs/selftest")

    verify = subparsers.add_parser("verify", help="核对输出 JSON 与 SQLite 一致性")
    verify.add_argument("--output-dir", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            result = run_generation(args.sample_config, args.output_dir)
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif args.command == "process":
            result = run_process(
                args.output_dir,
                args.plan_config,
                audio_path=args.audio,
                ground_truth_path=args.ground_truth,
                sample_config_path=args.sample_config,
            )
            print(f"处理完成: {args.output_dir}")
            print(
                f"事件数={result['manifest']['counts']['events']}，"
                f"映射={result['manifest']['counts']['mappings']}，"
                f"遗漏={result['manifest']['counts']['omissions']}，"
                f"越序对={result['manifest']['counts']['out_of_order_pairs']}，"
                f"未识别={result['manifest']['counts']['unrecognized']}"
            )
            print(f"报告: {Path(result['paths']['summary_report'])}")
            print(f"SQLite: {Path(args.output_dir) / 'fire_drill.sqlite3'}")
            if not result["consistency"]["ok"]:
                print("一致性检查未通过，详见 consistency_check.json", file=sys.stderr)
                return 2
        elif args.command == "run-all":
            result = run_all(args.sample_config, args.plan_config, args.output_dir)
            print(f"端到端完成: {args.output_dir}")
            print(
                f"事件数={result['manifest']['counts']['events']}，"
                f"映射={result['manifest']['counts']['mappings']}，"
                f"遗漏={result['manifest']['counts']['omissions']}，"
                f"越序对={result['manifest']['counts']['out_of_order_pairs']}，"
                f"未识别={result['manifest']['counts']['unrecognized']}"
            )
            print(f"报告: {Path(result['paths']['summary_report'])}")
            print(f"SQLite: {Path(args.output_dir) / 'fire_drill.sqlite3'}")
            if not result["consistency"]["ok"]:
                print("一致性检查未通过，详见 consistency_check.json", file=sys.stderr)
                return 2
        elif args.command == "selftest":
            from .selftest import run_selftest

            report = run_selftest(args.output_root)
            print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
            if not report["ok"]:
                return 2
        elif args.command == "verify":
            result = run_consistency_check(args.output_dir)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["ok"] else 2
    except FireDrillError as exc:
        print(f"配置或输入错误: {exc}", file=sys.stderr)
        return 3
    except (FileNotFoundError, ValueError, KeyError) as exc:
        print(f"运行失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
