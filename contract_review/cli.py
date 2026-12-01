from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .graph import query_graph
from .pipeline import ReviewPipeline


def _review_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="contract_review review",
        description="抽取合同条款、消解版本、写入知识图谱并检测互斥冲突",
    )
    parser.add_argument("--contract-dir", required=True, type=Path, help="合同样本目录")
    parser.add_argument(
        "--topic",
        action="append",
        default=[],
        help="查询主题，可重复或用逗号分隔；默认 all",
    )
    parser.add_argument("--output", required=True, type=Path, help="审阅结果 JSON 文件")
    parser.add_argument("--db", type=Path, help="SQLite 输出路径")
    parser.add_argument("--snapshot-dir", type=Path, help="审阅快照目录")
    parser.add_argument("--as-of", help="查询时点 YYYY-MM-DD；默认最晚签署/生效日")
    parser.add_argument("--annotations", type=Path, help="覆盖默认人工标注路径")
    return parser


def _query_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="contract_review query",
        description="按条款主题和查询时点检索 SQLite 合同知识图谱",
    )
    parser.add_argument("--db", required=True, type=Path, help="SQLite 图谱路径")
    parser.add_argument("--topic", required=True, help="条款主题，如 rent 或 termination")
    parser.add_argument("--at", required=True, help="查询时点 YYYY-MM-DD")
    parser.add_argument("--fingerprint", help="可选：指定合同内容指纹")
    parser.add_argument("--output", type=Path, help="将查询结果写入 JSON；省略则打印")
    return parser


def _write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] not in {"review", "query", "-h", "--help"}:
        args.insert(0, "review")
    if args[0] in {"-h", "--help"}:
        args.insert(0, "review")

    parser = argparse.ArgumentParser(
        prog="contract_review",
        description="商业地产租赁合同条款审阅与版本图谱",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    review_parser = _review_parser()
    review_parser.set_defaults(func=lambda ns: _run_review(ns))
    subparsers.add_parser("review", parents=[review_parser], add_help=False)
    query_parser = _query_parser()
    query_parser.set_defaults(func=lambda ns: _run_query(ns))
    subparsers.add_parser("query", parents=[query_parser], add_help=False)

    namespace = parser.parse_args(args)
    try:
        return namespace.func(namespace)
    except (OSError, ValueError, FileNotFoundError, sqlite3.Error) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


def _run_review(args: argparse.Namespace) -> int:
    output = args.output.resolve()
    db_path = (args.db or output.with_suffix(".sqlite3")).resolve()
    snapshot_dir = (args.snapshot_dir or output.parent / "snapshots").resolve()
    pipeline = ReviewPipeline(
        contract_dir=args.contract_dir,
        topics=args.topic,
        as_of=args.as_of,
        db_path=db_path,
        snapshot_dir=snapshot_dir,
        annotations_path=args.annotations,
    )
    result = pipeline.run(output)
    conflict_count = len(result["conflicts"])
    print(
        "审阅完成: "
        f"{result['graph']['node_count']} 个条款节点, "
        f"{result['graph']['edge_count']} 条确定关系, "
        f"{conflict_count} 条冲突"
    )
    print(f"结果文件: {output}")
    print(f"SQLite 图谱: {db_path}")
    print(f"审阅快照: {result['snapshot_path']}")
    comparison = result["snapshot_comparison"]
    if comparison["status"] == "version_changed":
        print("合同版本发生变化:")
        for change in comparison["changed_current_versions"]:
            print(
                f"  - {change['topic']}: "
                f"{', '.join(change['before']) or '(无)'} -> "
                f"{', '.join(change['after']) or '(无)'}"
            )
    elif comparison["status"] == "same_version":
        print("合同内容指纹与上一快照一致，快照字段可重复。")
    return 0


def _run_query(args: argparse.Namespace) -> int:
    result = query_graph(
        db_path=args.db,
        topic=args.topic,
        as_of=args.at,
        contract_fingerprint=args.fingerprint,
    )
    if args.output:
        _write_json(args.output, result)
        print(f"查询结果: {args.output}")
    else:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 0
