#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kitchen_migration.baseline import build_baseline
from kitchen_migration.database import connect
from kitchen_migration.reports import (
    export_clean_vs_resumed,
    export_dispositions,
    export_resumed_verification,
    export_write_attribution,
    export_rollback_resume,
)
from kitchen_migration.workspace import Workspace


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _workspace(args: argparse.Namespace) -> Workspace:
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent
    return Workspace(root)


def cmd_init(args: argparse.Namespace) -> int:
    workspace = _workspace(args)
    manifest = workspace.initialize(force=True)
    _print_json(
        {
            "status": "INITIALIZED",
            "root": str(workspace.root),
            "manifest": manifest,
        }
    )
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    workspace = _workspace(args)
    workspace.ensure_initialized()
    mapping = workspace.load_schema_mapping()
    batches = workspace.load_batches()
    _print_json(
        {
            "status": "PLANNED",
            "target_tables": ["orders", "order_items"],
            "batch_count": len(batches),
            "field_mappings": len(mapping["field_mappings"]),
            "unmigratable_columns": len(mapping["unmigratable_columns"]),
            "report": str(workspace.report_dir / "batch_plan.json"),
        }
    )
    return 0


def _migration_exit_code(status: str) -> int:
    if status == "COMPLETE":
        return 0
    if status.startswith("INTERRUPTED"):
        return 3
    return 2


def cmd_migrate(args: argparse.Namespace) -> int:
    workspace = _workspace(args)
    result = workspace.run_migration(
        fail_batch=args.fail_batch,
        interrupt_batch=args.interrupt_batch,
        interrupt_after_commit_batch=args.interrupt_after_commit,
    )
    _print_json(
        {
            "status": result["status"],
            "state": result["state"],
            "batch_results": [
                {
                    "batch_no": item["batch_no"],
                    "status": item["status"],
                    "event_seqs": item["event_seqs"],
                    "stats": item.get("stats", {}),
                }
                for item in result["results"]
            ],
        }
    )
    return _migration_exit_code(result["status"])


def cmd_rollback(args: argparse.Namespace) -> int:
    workspace = _workspace(args)
    records = workspace.rollback_to(args.to)
    _print_json(
        {
            "status": "ROLLED_BACK",
            "target_batch": args.to,
            "records": records,
            "state": workspace.status()["state"],
        }
    )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    workspace = _workspace(args)
    _print_json(workspace.status())
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    workspace = _workspace(args)
    snapshot_rows = workspace.load_snapshot()
    events = workspace.load_events()
    if not workspace.baseline_db.exists():
        build_baseline(workspace.baseline_db, snapshot_rows, events)
    verification = export_resumed_verification(
        workspace.root, workspace.baseline_db, workspace.orders_db
    )
    comparison = None
    if workspace.clean_db.exists():
        comparison = export_clean_vs_resumed(
            workspace.root, workspace.clean_db, workspace.orders_db
        )
    conn = connect(workspace.orders_db)
    try:
        export_write_attribution(workspace.root, conn)
        dispositions = export_dispositions(
            workspace.root,
            conn,
            workspace.load_schema_mapping(),
            snapshot_rows,
            events,
        )
        rollback_report = export_rollback_resume(
            workspace.root, conn, len(workspace.load_batches())
        )
    finally:
        conn.close()
    _print_json(
        {
            "status": "VERIFIED" if verification["passed"] else "FAILED",
            "verification": {
                "passed": verification["passed"],
                "mismatch_count": verification["mismatch_count"],
                "state_hash": verification["actual_state_hash"],
            },
            "clean_vs_resumed": comparison,
            "half_migrated_rows": dispositions["summary"]["half_migrated_rows"],
            "state_consistency": rollback_report["state_consistency"],
        }
    )
    return 0 if verification["passed"] else 1


def cmd_demo(args: argparse.Namespace) -> int:
    workspace = _workspace(args)
    result = workspace.run_demo()
    _print_json(result)
    checks = result["checks"]
    return 0 if all(checks.values()) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "标准库实现的餐饮订单扁平表拆分迁移实验：schema 归一、兼容视图、"
            "并发写入、批次位点、回滚续算与全量基准比对。"
        )
    )
    parser.add_argument(
        "--root",
        help="工作目录；默认使用入口脚本所在目录。",
    )
    subparsers = parser.add_subparsers(dest="command")

    init_parser = subparsers.add_parser("init", help="重建固定种子数据与三份 schema")
    init_parser.set_defaults(func=cmd_init)

    plan_parser = subparsers.add_parser("plan", help="输出字段映射与批次视图切换计划")
    plan_parser.set_defaults(func=cmd_plan)

    migrate_parser = subparsers.add_parser("migrate", help="从当前位点向后迁移")
    migrate_parser.add_argument("--fail-batch", type=int)
    migrate_parser.add_argument("--interrupt-batch", type=int)
    migrate_parser.add_argument("--interrupt-after-commit", type=int)
    migrate_parser.set_defaults(func=cmd_migrate)

    resume_parser = subparsers.add_parser("resume", help="从已提交批次之后续算")
    resume_parser.add_argument("--fail-batch", type=int)
    resume_parser.add_argument("--interrupt-batch", type=int)
    resume_parser.add_argument("--interrupt-after-commit", type=int)
    resume_parser.set_defaults(func=cmd_migrate)

    rollback_parser = subparsers.add_parser(
        "rollback", help="逆序回滚到指定位点，可回到 0"
    )
    rollback_parser.add_argument("--to", type=int, required=True)
    rollback_parser.set_defaults(func=cmd_rollback)

    status_parser = subparsers.add_parser("status", help="检查位点、视图与数据一致性")
    status_parser.set_defaults(func=cmd_status)

    verify_parser = subparsers.add_parser("verify", help="与独立全量基准逐订单逐明细比对")
    verify_parser.set_defaults(func=cmd_verify)

    demo_parser = subparsers.add_parser(
        "demo", help="完整运行全量、故障、中断、逆序回滚与续算验收"
    )
    demo_parser.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args.command = "demo"
        args.func = cmd_demo
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())

