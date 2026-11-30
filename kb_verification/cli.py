"""Command-line interface for the offline citation verifier."""

from __future__ import annotations

import argparse
import sys

from .errors import BusinessError
from .pipeline import run_pipeline


FATAL_ERROR_CODES = {
    "E_INPUT",
    "E_INVALID_JSON",
    "E_INVALID_INDEX",
    "E_INVALID_QUERY",
    "E_INVALID_DRAFT",
    "E_NO_QUERIES",
    "E_OUTPUT",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kb-verify",
        description=(
            "离线执行查询意图分类、同义改写、多路片段召回、"
            "逐陈述引用核验并生成可信答案报告"
        ),
    )
    parser.add_argument(
        "--fragments",
        "--index",
        dest="fragments",
        required=True,
        help="知识库片段索引 JSON 路径",
    )
    parser.add_argument(
        "--queries",
        "--questions",
        dest="queries",
        required=True,
        help="用户查询清单 JSON 路径",
    )
    parser.add_argument(
        "--drafts",
        "--answers",
        dest="drafts",
        required=True,
        help="带引用标记的答案草稿 JSON 路径",
    )
    parser.add_argument(
        "--output",
        "--out",
        "--report",
        dest="output",
        required=True,
        help="核验报告输出 JSON 路径",
    )
    parser.add_argument(
        "--batch",
        action="store_true",
        help="批处理全部查询；单条业务错误写入报告且不影响其他查询",
    )
    parser.add_argument(
        "--query-id",
        help="仅处理指定 query_id（仍可通过 --batch 写入批处理模式报告）",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="不向 stderr 输出成功摘要",
    )
    parser.add_argument(
        "--version",
        action="version",
        version="kb-verify 1.0.0",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report, errors = run_pipeline(
            args.fragments,
            args.queries,
            args.drafts,
            args.output,
            batch=args.batch,
            query_id=args.query_id,
        )
    except BusinessError as exc:
        print(f"{exc.code}: {exc.message}", file=sys.stderr)
        return 2

    for error in errors:
        prefix = error.query_id or "-"
        print(f"{prefix} {error.code}: {error.message}", file=sys.stderr)
    if not args.quiet:
        summary = report.get("summary", {})
        print(
            "报告已写入 {path}；成功 {ok}，失败 {failed}，原子陈述 {statements}。".format(
                path=args.output,
                ok=summary.get("queries_succeeded", 0),
                failed=summary.get("queries_failed", 0),
                statements=summary.get("statements_total", 0),
            ),
            file=sys.stderr,
        )

    if any(error.code in FATAL_ERROR_CODES for error in errors):
        return 2
    if args.batch:
        return 0
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

