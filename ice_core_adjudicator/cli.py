from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from .io_utils import sha256_file
from .pipeline import DEFAULT_DB_PATH, DEFAULT_DATA_DIR, DEFAULT_OUTPUT_DIR, run_rebuild
from .persistence import database_dump_hash, fetch_barcode_dossier, write_sqlite
from .reports import canonical_report_hash
from .sample_generator import DEFAULT_SEED, generate_sample_dataset
from .adjudicator import build_analysis, load_dataset


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ice_core_adjudicator",
        description="Replay low-bit extensible hash expansion and adjudicate ice-core barcode queries.",
    )
    subparsers = parser.add_subparsers(dest="command")

    generate_parser = subparsers.add_parser("generate", help="Generate deterministic sample CSV/JSONL files.")
    generate_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)

    rebuild_parser = subparsers.add_parser("rebuild", help="Rebuild index, reports and SQLite state.")
    rebuild_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    rebuild_parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    rebuild_parser.add_argument("--db", type=Path, default=None)
    rebuild_parser.add_argument("--capacity", type=int, default=4)
    rebuild_parser.add_argument("--initial-depth", type=int, default=2)
    rebuild_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)

    history_parser = subparsers.add_parser("history", help="Show barcode ownership and query history from SQLite.")
    history_parser.add_argument("--barcode", required=True, help="Exact barcode or numeric key fragment.")
    history_parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)

    repeat_parser = subparsers.add_parser("check-repeat", help="Run the analysis twice and compare deterministic outputs.")
    repeat_parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    repeat_parser.add_argument("--capacity", type=int, default=4)
    repeat_parser.add_argument("--initial-depth", type=int, default=2)
    repeat_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)

    return parser


def _cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_sample_dataset(args.data_dir, args.seed)
    print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _cmd_rebuild(args: argparse.Namespace) -> int:
    result = run_rebuild(
        data_dir=args.data_dir,
        output_dir=args.output_dir,
        db_path=args.db,
        capacity=args.capacity,
        initial_directory_depth=args.initial_depth,
        seed=args.seed,
    )
    report = result["report"]
    counts = report["counts"]
    paths = result["paths"]

    print("冰芯索引扩容裁决完成")
    print(f"  样本条码: {counts['samples']} | 唯一入库: {counts['resolved_unique_barcodes']} | 冲突组: {counts['conflicts']}")
    print(f"  分裂事件: {counts['split_events']} | 目录翻倍: {counts['directory_doublings']}")
    print(f"  查询双读记录: {counts['query_visibility_rows']} | 过渡差异: {counts['discrepancies']}")
    print(f"  最终核对: 漏检 {counts['final_missing']}，错指 {counts['final_wrong_location']}")
    print(f"  目录深度: {report['stability']['initial_directory_depth']} -> {report['stability']['final_directory_depth']}")
    print(f"  桶数: {report['stability']['initial_bucket_count']} -> {report['stability']['final_bucket_count']}")
    print(f"  稳定性: {report['stability']['conclusion']}")
    print(f"  JSON 报告: {paths['report_json']}")
    print(f"  Markdown: {paths['markdown_report']}")
    print(f"  SQLite: {paths['sqlite_db']}")

    if report["invariant_issues"] or report["resolution_warnings"]["ledger_location_mismatches"]:
        print("发现内部一致性问题：", file=sys.stderr)
        print(json.dumps(
            {
                "invariant_issues": report["invariant_issues"],
                "ledger_location_mismatches": report["resolution_warnings"]["ledger_location_mismatches"],
            },
            ensure_ascii=False,
            indent=2,
        ), file=sys.stderr)
        return 1
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    dossier = fetch_barcode_dossier(args.db, args.barcode)
    print(json.dumps(dossier, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _cmd_check_repeat(args: argparse.Namespace) -> int:
    report_one = build_analysis(
        args.data_dir,
        capacity=args.capacity,
        initial_directory_depth=args.initial_depth,
        seed=args.seed,
    )
    report_two = build_analysis(
        args.data_dir,
        capacity=args.capacity,
        initial_directory_depth=args.initial_depth,
        seed=args.seed,
    )
    hash_one = canonical_report_hash(report_one)
    hash_two = canonical_report_hash(report_two)
    if hash_one != hash_two:
        print(f"报告哈希不一致: {hash_one} != {hash_two}", file=sys.stderr)
        return 1

    dataset = load_dataset(args.data_dir)
    with tempfile.TemporaryDirectory(prefix="ice-repeat-") as temp_name:
        temp_dir = Path(temp_name)
        db_one = temp_dir / "one.sqlite3"
        db_two = temp_dir / "two.sqlite3"
        write_sqlite(report_one, db_one, dataset=dataset, report_hash=hash_one)
        write_sqlite(report_two, db_two, dataset=dataset, report_hash=hash_two)
        db_hash_one = database_dump_hash(db_one)
        db_hash_two = database_dump_hash(db_two)

    print(json.dumps(
        {
            "canonical_report_sha256": hash_one,
            "sqlite_dump_sha256": db_hash_one,
            "report_repeatable": hash_one == hash_two,
            "sqlite_repeatable": db_hash_one == db_hash_two,
        },
        ensure_ascii=False,
        indent=2,
    ))
    if db_hash_one != db_hash_two:
        print("SQLite 逻辑转储哈希不一致", file=sys.stderr)
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["rebuild"]
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        return _cmd_generate(args)
    if args.command == "rebuild":
        return _cmd_rebuild(args)
    if args.command == "history":
        return _cmd_history(args)
    if args.command == "check-repeat":
        return _cmd_check_repeat(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
