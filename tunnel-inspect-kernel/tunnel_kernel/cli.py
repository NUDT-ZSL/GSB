"""命令行入口：`python run.py` 或 `python -m tunnel_kernel`。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from .pipeline import build_run
from .report import build_json_report, dumps_json, render_text
from .verify import check_bundle, run_acceptance


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tunnel-kernel",
        description="隧道巡检批次工作流推进内核：确定性生成、解析校验、状态重建、超时判定与补传一致性比对（仅标准库）。",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--seed", type=int, default=20261206, help="确定性生成器固定种子")
    parser.add_argument("--batches", type=int, default=12, help="生成批次数量（至少 4，覆盖四类样本）")
    parser.add_argument(
        "--timeout", type=int, default=80, dest="timeout_limit",
        help="超时上限（逻辑时刻差，非真实挂钟）",
    )
    parser.add_argument("--horizon", type=int, default=None, help="运行逻辑视界（默认取全部已接受事件最大逻辑时刻）")
    parser.add_argument("--input-dir", default=None, help="从 JSON 目录读取原始记录（manifests/sign/receipt/supplement）")
    parser.add_argument("--output", "-o", default=None, help="报告输出文件路径；缺省输出到标准输出")
    parser.add_argument("--format", choices=["text", "json"], default="text", help="报告格式")
    parser.add_argument(
        "--verify", action="store_true",
        help="运行内置验收：多配置真值核对、四类样本断言、确定性复现与重推一致性",
    )
    return parser


def _write_output(text: str, output: Optional[str]) -> None:
    if output:
        path = Path(output)
        if path.parent and str(path.parent) not in ("", "."):
            path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"报告已写入: {path.resolve()}", file=sys.stderr)
    else:
        sys.stdout.write(text)
        if not text.endswith("\n"):
            sys.stdout.write("\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.verify:
        ok, acceptance_text = run_acceptance()
        _write_output(acceptance_text, args.output)
        return 0 if ok else 1

    if args.timeout_limit < 1:
        parser.error("--timeout 必须为正整数")
    if not args.input_dir and args.batches < 4:
        parser.error("--batches 至少为 4，以覆盖交接先到/回执缺失/同刻/超时四类样本")

    try:
        bundle = build_run(
            seed=args.seed,
            batch_count=args.batches,
            timeout_limit=args.timeout_limit,
            input_dir=args.input_dir,
            horizon=args.horizon,
        )
    except (ValueError, FileNotFoundError) as exc:
        print(f"运行失败: {exc}", file=sys.stderr)
        return 2

    checks = check_bundle(bundle) if bundle.truth is not None else []
    if args.format == "json":
        report = build_json_report(bundle, checks if bundle.truth is not None else None)
        output_text = dumps_json(report)
    else:
        output_text = render_text(bundle, checks if bundle.truth is not None else None)

    _write_output(output_text, args.output)

    if bundle.mode == "deterministic-generator" and checks and not all(check.ok for check in checks):
        failed = [check.name for check in checks if not check.ok]
        print(f"真值核对存在失败项: {failed}", file=sys.stderr)
        return 1
    return 0
