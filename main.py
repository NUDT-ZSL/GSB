#!/usr/bin/env python3
"""Command-line entry for the batch, lineage, and verification pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pipeline import PipelineError, export_artifacts, run_incremental
from rebuild_full import rebuild_and_compare


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", default="artifacts/platform.db")
    parser.add_argument("--records", default="artifacts/records.jsonl")
    parser.add_argument(
        "--declarations",
        default="artifacts/instrument_declarations.json",
    )
    parser.add_argument("--events", default="artifacts/reconnect_events.json")
    parser.add_argument("--output-dir", default="artifacts")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "按批次事务写入仪器测量版本链，执行局部可见状态重算，"
            "并与独立全量重建基准逐键逐版本比对"
        )
    )
    subparsers = parser.add_subparsers(dest="command")

    all_parser = subparsers.add_parser(
        "all", help="增量写入、导出报表并运行全量重建比对"
    )
    add_common_arguments(all_parser)
    all_parser.add_argument(
        "--limit-batches",
        type=int,
        default=None,
        help="本次最多提交的新批次数，用于验证断点续算",
    )
    all_parser.add_argument(
        "--allow-mismatch",
        action="store_true",
        help="全量比对有差异时仍返回退出码 0",
    )

    ingest_parser = subparsers.add_parser(
        "ingest", help="仅执行幂等的增量批事务写入与产物导出"
    )
    add_common_arguments(ingest_parser)
    ingest_parser.add_argument(
        "--limit-batches", type=int, default=None, help="本次最多提交的新批次数"
    )

    export_parser = subparsers.add_parser(
        "export", help="从已提交数据库重新生成全部明细与报表"
    )
    add_common_arguments(export_parser)

    verify_parser = subparsers.add_parser(
        "verify", help="运行独立全量重建并逐键逐版本比对"
    )
    add_common_arguments(verify_parser)
    verify_parser.add_argument(
        "--allow-mismatch",
        action="store_true",
        help="存在差异时仍返回退出码 0",
    )
    verify_parser.add_argument(
        "--mismatch-limit", type=int, default=100, help="每类差异明细最多保留条数"
    )

    reset_parser = subparsers.add_parser(
        "reset", help="删除目标数据库后重新执行完整链路"
    )
    add_common_arguments(reset_parser)
    reset_parser.add_argument(
        "--limit-batches", type=int, default=None, help="本次最多提交的新批次数"
    )
    reset_parser.add_argument(
        "--allow-mismatch",
        action="store_true",
        help="全量比对有差异时仍返回退出码 0",
    )
    return parser


def remove_database_files(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(db_path) + suffix)
        if candidate.exists():
            candidate.unlink()


def make_rebuild_args(args: argparse.Namespace) -> dict[str, Any]:
    output_dir = Path(args.output_dir)
    return {
        "db_path": Path(args.db),
        "records_path": Path(args.records),
        "declarations_path": Path(args.declarations),
        "events_path": Path(args.events),
        "output_path": output_dir / "full_rebuild_compare.json",
        "baseline_path": output_dir / "full_rebuild_baseline.json",
    }


def execute_ingest(args: argparse.Namespace) -> dict[str, Any]:
    return run_incremental(
        db_path=Path(args.db),
        records_path=Path(args.records),
        declarations_path=Path(args.declarations),
        events_path=Path(args.events),
        output_dir=Path(args.output_dir),
        limit_batches=args.limit_batches,
    )


def execute_verify(
    args: argparse.Namespace, *, mismatch_limit: int = 100
) -> dict[str, Any]:
    rebuild_args = make_rebuild_args(args)
    return rebuild_and_compare(
        **rebuild_args,
        mismatch_limit=mismatch_limit,
    )


def print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def command_all(args: argparse.Namespace) -> int:
    result = execute_ingest(args)
    verify = execute_verify(args)
    summary = {
        "ingest": result["ingest"],
        "database_summary": result["summary"],
        "verification": {
            "ok": verify["ok"],
            "difference_count": verify["difference_count"],
            "counts": verify["counts"],
        },
    }
    print_json(summary)
    return 0 if verify["ok"] or args.allow_mismatch else 1


def command_ingest(args: argparse.Namespace) -> int:
    result = execute_ingest(args)
    print_json(
        {
            "ingest": result["ingest"],
            "summary": {
                key: value
                for key, value in result["summary"].items()
                if key != "batches"
            },
        }
    )
    return 0


def command_export(args: argparse.Namespace) -> int:
    summary = export_artifacts(Path(args.db), Path(args.output_dir))
    print_json(
        {
            key: value
            for key, value in summary.items()
            if key != "batches"
        }
    )
    return 0


def command_verify(args: argparse.Namespace) -> int:
    result = execute_verify(args, mismatch_limit=args.mismatch_limit)
    print_json(
        {
            "ok": result["ok"],
            "difference_count": result["difference_count"],
            "counts": result["counts"],
            "report": str(Path(args.output_dir) / "full_rebuild_compare.json"),
        }
    )
    return 0 if result["ok"] or args.allow_mismatch else 1


def command_reset(args: argparse.Namespace) -> int:
    remove_database_files(Path(args.db))
    return command_all(args)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0].startswith("-") and raw_args[0] not in {
        "-h",
        "--help",
    }:
        raw_args.insert(0, "all")
    elif not raw_args:
        raw_args = ["all"]
    args = parser.parse_args(raw_args)
    try:
        if args.command == "all":
            return command_all(args)
        if args.command == "ingest":
            return command_ingest(args)
        if args.command == "export":
            return command_export(args)
        if args.command == "verify":
            return command_verify(args)
        if args.command == "reset":
            return command_reset(args)
        parser.error(f"未支持的命令: {args.command}")
    except (PipelineError, FileNotFoundError, OSError, ValueError) as exc:
        print(f"执行失败: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

