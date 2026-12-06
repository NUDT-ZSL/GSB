from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .generator import generate_dataset
from .pipeline import execute_pipeline
from .report import render_human_report, write_json_report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m manuscript_room",
        description=(
            "本机离线运行的确定性手稿主题兴趣、推荐排序与增量复核内核"
        ),
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20261207,
        help="固定种子生成器种子（默认 20261207）",
    )
    parser.add_argument(
        "--input",
        type=Path,
        help="可选 JSON 输入；省略时运行固定种子演示数据集",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=Path("artifacts/manuscript_room.sqlite3"),
        help="SQLite 快照库路径",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("artifacts/manuscript_room_report.json"),
        help="完整 JSON 报告输出路径",
    )
    parser.add_argument(
        "--format",
        choices=("human", "json", "both"),
        default="human",
        help="stdout 输出格式",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        help="覆盖报告建议中的前列数量",
    )
    parser.add_argument(
        "--keep-db",
        action="store_true",
        help="保留已有 SQLite 库（默认在本次演示前重置）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.input:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
    else:
        payload = generate_dataset(args.seed)
    if args.top_n is not None:
        if args.top_n <= 0:
            raise SystemExit("--top-n 必须是正整数")
        payload["top_n"] = args.top_n

    report = execute_pipeline(
        payload,
        database_path=args.db,
        reset_database=not args.keep_db,
    )
    output_path = write_json_report(report, args.out)

    if args.format in ("human", "both"):
        print(render_human_report(report))
        print()
        print(f"完整 JSON 报告：{output_path}")
        print(f"SQLite 快照库：{args.db}")
    if args.format in ("json", "both"):
        print(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
        )
    return 0 if report["acceptance"]["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
