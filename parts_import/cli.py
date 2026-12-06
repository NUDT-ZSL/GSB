"""命令行入口：生成事件、运行导入、回看版本、执行验收复算。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .canonical import write_json, write_jsonl
from .events import SEED_DEFAULT, build_event_bundle, scenario_summary
from .engine import run_pipeline
from .schema_loader import load_schema
from .snapshot_store import load_version_index, render_table_at_version

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MAIN_RUN = REPO_ROOT / "output" / "run_main"
DEFAULT_CROSS_RUN = REPO_ROOT / "output" / "run_full_rollback"
DEFAULT_EVENTS_DIR = REPO_ROOT / "output" / "generated"


def _resolve_out(value: str | None, default: Path) -> Path:
    if not value:
        return default
    path = Path(value)
    return path if path.is_absolute() else Path.cwd() / path


def generate_events_command(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按固定整数种子生成事件流（仅生成，不导入）")
    parser.add_argument("--seed", type=int, default=SEED_DEFAULT)
    parser.add_argument("--scenario", choices=["main", "cross-rollback"], default="main")
    parser.add_argument("--out", default=None, help="输出 JSONL 路径或目录")
    args = parser.parse_args(argv)

    bundle = build_event_bundle(args.scenario, args.seed)
    if args.out:
        out_path = Path(args.out)
        if out_path.suffix != ".jsonl":
            out_path = out_path / f"events_seed{args.seed}.jsonl"
    else:
        out_path = DEFAULT_EVENTS_DIR / f"events_{args.scenario}_seed{args.seed}.jsonl"
    events = bundle["batches"][0]["events"]
    write_jsonl(out_path, events)
    meta_path = out_path.with_suffix(".meta.json")
    write_json(
        meta_path,
        {
            "seed": args.seed,
            "scenario": args.scenario,
            "event_count": len(events),
            "event_type_counts": scenario_summary(events),
            "event_ids": [event["event_id"] for event in events],
        },
    )
    print(f"[generate-events] seed={args.seed} scenario={args.scenario}")
    print(f"[generate-events] 写入 {out_path}（{len(events)} 条事件）")
    print(f"[generate-events] 元数据 {meta_path}")
    for scenario_tag in ("cycle_chain", "orphan_dangling_part", "unique_duplicate_first",
                         "unique_duplicate_second", "immediate_unique_duplicate",
                         "immediate_fk_missing_catalog"):
        matches = [event["event_id"] for event in events if event.get("scenario") == scenario_tag]
        if matches:
            print(f"  - 构造场景 {scenario_tag}: {matches}")
    return 0


def run_command(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="运行批量导入：延迟校验、裁决、快照与日记")
    parser.add_argument("--scenario", choices=["main", "cross-rollback"], default="main")
    parser.add_argument("--seed", type=int, default=SEED_DEFAULT)
    parser.add_argument("--out-dir", default=None)
    args = parser.parse_args(argv)

    schema = load_schema()
    bundle = build_event_bundle(args.scenario, args.seed)
    if args.out_dir:
        run_dir = _resolve_out(args.out_dir, DEFAULT_MAIN_RUN)
    else:
        run_dir = DEFAULT_MAIN_RUN if args.scenario == "main" else DEFAULT_CROSS_RUN

    print(f"[run] schema={schema['schema_name']} seed={args.seed} scenario={args.scenario}")
    print(f"[run] 输出目录 {run_dir}")
    summary = run_pipeline(run_dir, schema, bundle)
    for batch in summary["batches"]:
        print(
            f"[run] {batch['batch_id']}: 事件 {batch['event_count']} 条 -> "
            f"裁决 {batch['verdict']}，版本 v{batch['version']}，"
            f"摘要 {batch['validation_summary']}，"
            f"回滚族 {batch['rollback_families']}"
        )
    print(f"[run] 日记条目 {summary['diary_entry_count']}，哈希链有效={summary['diary_chain_valid']}")
    print(f"[run] 当前版本 v{summary['current_version']}；产物见 {run_dir}")
    return 0


def view_command(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="按版本号回看历史版本下的表状态（默认适配关系表）")
    parser.add_argument("--run", default=str(DEFAULT_MAIN_RUN), help="运行产物目录")
    parser.add_argument("--version", type=int, default=None, help="版本号；默认当前版本")
    parser.add_argument("--table", default="fitments")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON 行")
    args = parser.parse_args(argv)

    run_dir = Path(args.run)
    if not run_dir.is_absolute():
        run_dir = Path.cwd() / run_dir
    index = load_version_index(run_dir)
    version = args.version if args.version is not None else index.get("current_version", 0)
    try:
        columns, rows = render_table_at_version(run_dir, version, args.table)
    except FileNotFoundError as exc:
        print(f"[view] 错误：{exc}", file=sys.stderr)
        return 2
    print(f"[view] {run_dir} :: {args.table} @ v{version}（{len(rows)} 行）")
    if args.json:
        import json
        print(json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    display_cols = [
        col for col in columns
        if col in ("fitment_id", "family_id", "part_id", "vehicle_model",
                   "year_range", "relation_type", "related_fitment_id",
                   "catalog_version_id", "part_id", "catalog_code", "name",
                   "primary_fitment_id", "version_id", "edition", "released_on")
    ] or columns
    print(" | ".join(display_cols))
    print("-" * 80)
    for row in rows:
        print(" | ".join("" if row.get(col) is None else str(row.get(col)) for col in display_cols))
    return 0


def verify_command(argv: Sequence[str] | None = None) -> int:
    from .verify import run_verification

    parser = argparse.ArgumentParser(description="独立复算与验收检查")
    parser.add_argument("--main-run", default=str(DEFAULT_MAIN_RUN))
    parser.add_argument("--cross-run", default=str(DEFAULT_CROSS_RUN))
    parser.add_argument("--seed", type=int, default=SEED_DEFAULT)
    parser.add_argument("--skip-determinism", action="store_true")
    args = parser.parse_args(argv)
    report = run_verification(
        main_run=Path(args.main_run),
        cross_run=Path(args.cross_run),
        seed=args.seed,
        check_determinism=not args.skip_determinism,
    )
    print_verification_report(report)
    return 0 if report["all_passed"] else 1


def print_verification_report(report: dict) -> None:
    print("=" * 78)
    print("验收复算报告")
    print("=" * 78)
    for check in report["checks"]:
        marker = "PASS" if check["passed"] else "FAIL"
        print(f"[{marker}] {check['name']}: {check['detail']}")
    print("-" * 78)
    print(f"总计 {report['passed']}/{report['total']} 项通过；all_passed={report['all_passed']}")
    if report.get("report_path"):
        print(f"报告已写入 {report['report_path']}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="parts-import", description="部件图册延迟约束导入工具")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("generate-events", help="生成种子事件流")
    sub.add_parser("run", help="运行导入流水线")
    sub.add_parser("view", help="回看历史版本")
    sub.add_parser("verify", help="独立验收复算")
    args = parser.parse_args(argv)
    if args.command == "generate-events":
        return generate_events_command(argv[1:] if argv else sys.argv[2:])
    if args.command == "run":
        return run_command(argv[1:] if argv else sys.argv[2:])
    if args.command == "view":
        return view_command(argv[1:] if argv else sys.argv[2:])
    if args.command == "verify":
        return verify_command(argv[1:] if argv else sys.argv[2:])
    return 2
