"""命令行入口：generate（固定种子样本）/ evaluate（读输入目录写 JSON 报告）。"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Sequence

from . import __version__
from .engine import run_evaluation
from .errors import E_INTERNAL, EvalError
from .jsonio import write_json
from .report import render_markdown
from .validate import load_input_dir


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="luxeval",
        description="展厅夜间调光变更风险排演离线评估内核（Python 标准库）",
    )
    sub = parser.add_subparsers(dest="command")

    gen = sub.add_parser("generate", help="按固定种子生成全部样本与内嵌真值")
    gen.add_argument("--input-dir", default="data/input", help="JSON 输入目录（默认 data/input）")
    gen.add_argument("--truth", default="data/ground_truth.json", help="内嵌真值输出路径")

    ev = sub.add_parser("evaluate", help="读取本地 JSON 输入目录并写出 JSON 报告")
    ev.add_argument("--input", required=True, help="输入 JSON 目录")
    ev.add_argument("--output", required=True, help="报告 JSON 输出路径")
    ev.add_argument("--markdown", default=None, help="Markdown 报告路径（默认与 JSON 同 stem 的 .md）")
    ev.add_argument("--no-markdown", action="store_true", help="不写出 Markdown 报告")
    return parser


def cmd_generate(args: argparse.Namespace) -> int:
    from .generate import generate_all

    truth = generate_all(args.input_dir, args.truth)
    print(f"[generate] 固定种子=20261205 输入目录={args.input_dir}")
    print(f"[generate] 内嵌真值={args.truth}")
    print(f"[generate] 终端真值 {len(truth['terminal_states'])} 台、"
          f"展项风险真值 {len(truth['exhibit_risk'])} 个、"
          f"审批结论={truth['approval']['decision']}、监控清单={truth['approval']['watch_list']}")
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    data = load_input_dir(args.input)
    report = run_evaluation(data, args.input)
    write_json(args.output, report)
    md_path = args.markdown
    if not args.no_markdown:
        if md_path is None:
            md_path = os.path.splitext(args.output)[0] + ".md"
        markdown = render_markdown(report)
        os.makedirs(os.path.dirname(os.path.abspath(md_path)), exist_ok=True)
        with open(md_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(markdown)
    summary = report["summary"]
    print(f"[evaluate] 报告已写出: {args.output}")
    if not args.no_markdown:
        print(f"[evaluate] Markdown 报告: {md_path}")
    print(f"[evaluate] 审批建议={summary['approval_label']}({summary['approval_decision']}) "
          f"高风险展项={summary['high_risk_exhibit_ids']} "
          f"监控终端={summary['watch_list_ids']}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    # 允许 `python run.py --input ... --output ...` 省略 evaluate 子命令
    if raw and raw[0] not in ("generate", "evaluate", "-h", "--help", "--version"):
        raw = ["evaluate"] + raw
    parser = build_parser()
    args = parser.parse_args(raw)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        if args.command == "generate":
            return cmd_generate(args)
        return cmd_evaluate(args)
    except EvalError as exc:
        sys.stderr.write(exc.to_json() + "\n")
        return 2
    except Exception as exc:  # noqa: BLE001 - 归一化兜底错误摘要
        if os.environ.get("LUXEVAL_DEBUG"):
            raise
        error = EvalError(E_INTERNAL, f"内核未预期错误: {type(exc).__name__}: {exc}",
                          [{"exception_type": type(exc).__name__, "message": str(exc)}])
        sys.stderr.write(error.to_json() + "\n")
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
