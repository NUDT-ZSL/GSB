"""Command line interface: ``run``, ``query`` and ``verify``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import engine, report, storage
from .config import exit_code, load_config, repo_root
from .ingest import load_events, load_receipts, parse_messages

DEFAULT_DB = repo_root() / "var" / "kernel.sqlite3"
DEFAULT_OUTPUT = repo_root() / "output"


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _cmd_run(args: argparse.Namespace) -> int:
    config, samples_dir = load_config(args.samples)
    db_path = Path(args.db) if args.db else DEFAULT_DB
    output_dir = Path(args.output) if args.output else DEFAULT_OUTPUT

    if args.reset and db_path.exists():
        for suffix in ("", "-wal", "-shm"):
            target = Path(str(db_path) + suffix)
            if target.exists():
                target.unlink()

    messages, rejects = parse_messages(config, samples_dir)
    events = load_events(config, samples_dir)
    receipts = load_receipts(config, samples_dir)

    conn = storage.connect(db_path)
    try:
        storage.init_db(conn)
        result = engine.run_pipeline(
            conn, config, messages, rejects, events, receipts,
            stop_after=args.stop_after,
        )
        if result["status"] == "interrupted":
            print(
                f"[interrupted] 时间线共 {result['total']} 个条目，"
                f"已持久化到 gseq={result['last_gseq']} "
                f"(逻辑时刻 {result['last_logical_time']})，本次处理 {result['processed_now']} 条。"
            )
            print("再次执行 `python3 run.py run` 将从最后持久化位置续算。")
            return exit_code(config, "interrupted", 3)

        report_payload = result["report"]
        written = report.export_all(conn, output_dir)
        report_path = report.write_verification_report(output_dir, report_payload)

        counts = report_payload["counts"]
        print("[run] 完成：")
        print(f"  数据库: {db_path}")
        print(f"  产物目录: {output_dir}（{len(written)} 个账目文件 + {report_path.name}）")
        print(
            f"  合法消息 {counts['valid_messages']} | 流拒收 {counts['stream_reject_records']} "
            f"| 拉取越界拒收 {counts['fetch_range_rejects']}"
        )
        print(
            f"  位点推进 {counts['advance_entries']} | 回退 {counts['rollback_records']} "
            f"| 抑制 {counts['suppression_entries']} | 可见包裹 {counts['visible_barcodes']}"
        )
        print(
            f"  补发计划 {counts['resend_plans']}（已补发 {counts['resent_plans']}，"
            f"撤销标记 {counts['revoked_plans']}）| 归档 {counts['archive_entries']}"
        )
        print(
            f"  重复投递 {counts['duplicate_messages']} | 丢失消息 {counts['lost_messages']} "
            f"| 语义违规 {counts['semantic_violations']} | 警告 {counts['warnings']}"
        )
        print(f"  核验状态: {report_payload['status']} -> {report_path}")
        return 0
    finally:
        conn.close()


def _format_query_human(payload: dict[str, Any]) -> str:
    lines: list[str] = []
    if not payload["found"]:
        lines.append(f"[业务拒绝] {payload['code']}: {payload['barcode']}")
        lines.append(payload["message"])
        plans = payload.get("resend_plans", [])
        if plans:
            lines.append("关联补发计划:")
            for plan in plans:
                lines.append(
                    f"  - {plan['plan_id']} v{plan['version']} -> "
                    f"{plan['partition']}:{plan['target_offset']} "
                    f"status={plan['status']} revoke={plan['revoke']}"
                )
        return "\n".join(lines)

    visible = payload["visible_state"]
    basis = payload["basis"]
    support = payload.get("support_confirmation") or {}
    lines.append(f"包裹条码: {payload['barcode']}")
    lines.append(
        f"最新可见扫描状态: v{visible['version']}  扫描时刻={visible.get('scan_ts')}"
    )
    lines.append(
        f"依据消息: {basis['message_id']}  分区位点: {basis['position']}"
        f"（分区{basis['partition']} 位点{basis['offset']}）"
    )
    lines.append(
        f"支撑确认事件序号: event_seq={basis['confirm_event_seq']}"
        f"（分区内处理序 pseq={basis['confirm_pseq']}，批次={basis['batch_id']}，"
        f"消费者={support.get('consumer')}，逻辑时刻={support.get('logical_time')}）"
    )
    pending = payload.get("pending_resends", [])
    if pending:
        lines.append(f"待补发条目 ({len(pending)}):")
        for plan in pending:
            lines.append(
                f"  - {plan['plan_id']} v{plan['version']} 目标位点="
                f"{plan['partition']}:{plan['target_offset']} 原因={plan['reason_code']} "
                f"status={plan['status']} 撤销标记={int(plan['revoke'])}"
            )
    else:
        lines.append("待补发条目: 无")
    all_plans = payload.get("resend_plans", [])
    if all_plans and len(all_plans) != len(pending):
        lines.append("全部补发计划:")
        for plan in all_plans:
            lines.append(
                f"  - {plan['plan_id']} v{plan['version']} status={plan['status']} "
                f"revoke={int(plan['revoke'])}"
            )
    return "\n".join(lines)


def _cmd_query(args: argparse.Namespace) -> int:
    config, _samples = load_config(args.samples)
    db_path = Path(args.db) if args.db else DEFAULT_DB
    if not db_path.exists():
        print(
            f"[usage-error] 数据库不存在: {db_path}；请先运行 `python3 run.py run`",
            file=sys.stderr,
        )
        return exit_code(config, "usage_error", 1)

    conn = storage.connect(db_path)
    try:
        storage.init_db(conn)
        payload = engine.query_barcode(conn, args.barcode)
    finally:
        conn.close()

    if args.json:
        _print_json(payload)
    else:
        print(_format_query_human(payload))

    if not payload["found"]:
        return exit_code(config, "business_reject", 2)
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    config, _samples = load_config(args.samples)
    db_path = Path(args.db) if args.db else DEFAULT_DB
    output_dir = Path(args.output) if args.output else DEFAULT_OUTPUT
    if not db_path.exists():
        print(f"[usage-error] 数据库不存在: {db_path}；请先运行 `python3 run.py run`", file=sys.stderr)
        return exit_code(config, "usage_error", 1)

    conn = storage.connect(db_path)
    try:
        storage.init_db(conn)
        total = storage.get_meta(conn, "processed_items")
        report_payload = engine.collect_report(
            conn, config, timeline_total=int(total) if total is not None else None
        )
    finally:
        conn.close()

    report_path = report.write_verification_report(output_dir, report_payload)
    if args.json:
        _print_json(report_payload)
    else:
        print(f"核验状态: {report_payload['status']}")
        print(json.dumps(report_payload["counts"], ensure_ascii=False, indent=2))
        for check in report_payload["invariant_checks"]:
            flag = "OK " if check["ok"] else "FAIL"
            print(f"  [{flag}] {check['name']}: {check['detail']}")
        for violation in report_payload["semantic_violations"]:
            print(f"  [VIOLATION] {violation['code']} {violation.get('barcode')} "
                  f"event_seq={violation.get('event_seq')} -> {violation['detail']}")
        for warning in report_payload["warnings"]:
            print(f"  [WARN] {warning['code']} -> {warning['detail']}")
        print(f"报告已写入: {report_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="包裹分拨扫描消息内核：回放、裁决、账目、补发、归档与核验",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--samples", help="样本目录（默认仓库内 samples/）")
    common.add_argument("--db", help="SQLite 数据库路径（默认 var/kernel.sqlite3）")

    p_run = sub.add_parser(
        "run", parents=[common],
        help="解析样本并跑完整个内核，持久化并导出账目",
    )
    p_run.add_argument("--output", help="账目导出目录（默认 output/）")
    p_run.add_argument(
        "--stop-after",
        type=int,
        default=None,
        help="中断注入：仅处理全局时间线前 N 个条目后以退出码 3 持久化退出（验收续算用）",
    )
    p_run.add_argument("--reset", action="store_true", help="运行前删除旧数据库")
    p_run.set_defaults(func=_cmd_run)

    p_query = sub.add_parser(
        "query", parents=[common],
        help="按包裹条码查询最新可见扫描状态与证据链",
    )
    p_query.add_argument("--barcode", required=True, help="包裹条码，例如 PKG-1001")
    p_query.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_query.set_defaults(func=_cmd_query)

    p_verify = sub.add_parser(
        "verify", parents=[common],
        help="从 SQLite 账目重建核验报告",
    )
    p_verify.add_argument("--output", help="核验报告输出目录（默认 output/）")
    p_verify.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_verify.set_defaults(func=_cmd_verify)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
