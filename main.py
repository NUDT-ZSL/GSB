#!/usr/bin/env python3
"""再生资源包件凭证切片归档内核 —— 命令行入口。

仅使用标准库 sqlite3、hashlib、struct、json、random（另用 datetime 做时间计算）。

子命令：
  init       固定种子生成样本与事件流，并建立/重置 SQLite
  archive    切片归档 + 逐包结算账目 + 切片清单
  retrieve   按包件号/时间段调阅（header_only 或 full）
  repack     处理退回重包事件，输出新旧版本逐字段差异
  gc         按保留期与版本数回收旧版本数据切片
  lineage    沿包件号回溯重包链并标记异常
  audit      以全量扫描原始凭证为独立基准核对
  accounts   输出可复原存储账目
  demo       依次执行完整流程，输出单个 JSON 报告
"""

import argparse
import json
import os
from datetime import UTC, datetime, timedelta

from recycle_archive import accounting, archiver, audit, generator, lineage
from recycle_archive import reclamation, retrieval, storage

DEFAULT_DB = os.path.join("data", "archive.sqlite")
RETENTION_DAYS = 30
KEEP_LAST = 2


def dump(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False))


def cmd_init(args):
    if args.force or not os.path.exists(args.db):
        storage.reset_database(args.db)
    else:
        storage.initialize(args.db)

    conn = storage.connect(args.db)
    try:
        existing = conn.execute("SELECT COUNT(*) AS c FROM raw_vouchers").fetchone()["c"]
        if existing:
            dump({"step": "init", "skipped": True, "reason": "样本已存在，保留持久化状态"})
            return
        vouchers, events = generator.generate()
        generator.write_generated(conn, vouchers, events)
        dump(
            {
                "step": "init",
                "seed": generator.SEED,
                "voucher_count": len(vouchers),
                "event_count": len(events),
                "packages": sorted({item["package_id"] for item in vouchers}),
                "db_path": os.path.abspath(args.db),
            }
        )
    finally:
        conn.close()


def cmd_archive(args):
    conn = storage.connect(args.db)
    try:
        archived = archiver.archive_pending_creates(conn)
        accounts = archiver.settlement_accounts(conn)
        dump(
            {
                "step": "archive",
                "newly_archived": len(archived),
                "slice_listing": archiver.slice_listing_all(conn),
                "settlement_accounts": accounts,
            }
        )
    finally:
        conn.close()


def cmd_retrieve(args):
    conn = storage.connect(args.db)
    try:
        try:
            query_result = retrieval.query(
                conn,
                package_id=args.package,
                start_ts=args.start_ts,
                end_ts=args.end_ts,
                mode=args.mode,
            )
            results = query_result["results"]
            errors = query_result["errors"]
        except KeyError as exc:
            results = []
            errors = [
                {
                    "error": "data_slice_unavailable",
                    "message": str(exc).strip("'"),
                    "hint": "该版本数据切片已按保留期回收；header_only 模式仍可调阅头部字段",
                }
            ]
        dump(
            {
                "step": "retrieve",
                "mode": args.mode,
                "filters": {
                    "package_id": args.package,
                    "start_ts": args.start_ts,
                    "end_ts": args.end_ts,
                },
                "hit_count": len(results),
                "results": results,
                "errors": errors,
            }
        )
    finally:
        conn.close()


def cmd_repack(args):
    conn = storage.connect(args.db)
    try:
        diffs = archiver.process_repack_events(conn)
        dump(
            {
                "step": "repack",
                "processed_repack_events": len(diffs),
                "version_diffs": diffs,
            }
        )
    finally:
        conn.close()


def _demo_now_ts(conn):
    row = conn.execute("SELECT MAX(created_ts) AS latest FROM voucher_versions").fetchone()
    latest = row["latest"] or generator.BASE_TS
    moment = datetime.strptime(latest, "%Y-%m-%dT%H:%M:%S")
    return (moment + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")


def cmd_gc(args):
    conn = storage.connect(args.db)
    try:
        now_ts = args.now_ts or _demo_now_ts(conn)
        run_ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")
        result = reclamation.run_gc(
            conn,
            now_ts=now_ts,
            retention_days=args.retention_days,
            keep_last=args.keep_last,
            run_ts=run_ts,
        )
        dump({"step": "gc", **result})
    finally:
        conn.close()


def cmd_lineage(args):
    conn = storage.connect(args.db)
    try:
        dump({"step": "lineage", "chains": lineage.trace_lineage(conn)})
    finally:
        conn.close()


def cmd_audit(args):
    conn = storage.connect(args.db)
    try:
        dump({"step": "audit", **audit.baseline_audit(conn)})
    finally:
        conn.close()


def cmd_accounts(args):
    conn = storage.connect(args.db)
    try:
        dump({"step": "accounts", **accounting.storage_account(conn)})
    finally:
        conn.close()


def cmd_demo(args):
    if os.path.exists(args.db):
        os.remove(args.db)
    storage.initialize(args.db)
    conn = storage.connect(args.db)
    report = {}
    try:
        vouchers, events = generator.generate()
        generator.write_generated(conn, vouchers, events)
        report["1_generate"] = {
            "seed": generator.SEED,
            "voucher_count": len(vouchers),
            "event_count": len(events),
        }

        archived = archiver.archive_pending_creates(conn)
        report["2_archive"] = {
            "newly_archived": len(archived),
            "slice_listing": archiver.slice_listing_all(conn),
            "settlement_accounts": archiver.settlement_accounts(conn),
        }

        sample = archived[0]
        report["3_retrieve_header_only"] = retrieval.retrieve(
            conn, sample["package_id"], sample["version_no"], mode="header_only"
        )
        report["3_retrieve_full"] = retrieval.retrieve(
            conn, sample["package_id"], sample["version_no"], mode="full"
        )
        report["3_retrieve_by_time_window"] = retrieval.query(
            conn,
            start_ts="2026-10-01T00:00:00",
            end_ts="2026-10-20T23:59:59",
            mode="header_only",
        )["results"]

        report["4_repack"] = {
            "version_diffs": archiver.process_repack_events(conn)
        }

        now_ts = _demo_now_ts(conn)
        report["5_gc"] = reclamation.run_gc(
            conn,
            now_ts=now_ts,
            retention_days=RETENTION_DAYS,
            keep_last=KEEP_LAST,
            run_ts=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S"),
        )

        report["6_lineage"] = {"chains": lineage.trace_lineage(conn)}
        report["7_baseline_audit"] = audit.baseline_audit(conn)
        report["8_storage_accounts"] = accounting.storage_account(conn)
    finally:
        conn.close()
    dump(report)


def build_parser():
    parser = argparse.ArgumentParser(description="再生资源包件凭证切片归档内核")
    parser.add_argument("--db", default=DEFAULT_DB, help="SQLite 文件路径")
    sub = parser.add_subparsers(dest="command", required=True)

    init_parser = sub.add_parser("init", help="生成样本与事件流")
    init_parser.add_argument("--force", action="store_true", help="删除旧库后重建")
    init_parser.set_defaults(func=cmd_init)

    archive_parser = sub.add_parser("archive", help="切片归档与结算")
    archive_parser.set_defaults(func=cmd_archive)

    retrieve_parser = sub.add_parser("retrieve", help="调阅凭证")
    retrieve_parser.add_argument("--package", default=None)
    retrieve_parser.add_argument("--start-ts", dest="start_ts", default=None)
    retrieve_parser.add_argument("--end-ts", dest="end_ts", default=None)
    retrieve_parser.add_argument("--mode", choices=("header_only", "full"),
                                 default="header_only")
    retrieve_parser.set_defaults(func=cmd_retrieve)

    repack_parser = sub.add_parser("repack", help="处理退回重包事件")
    repack_parser.set_defaults(func=cmd_repack)

    gc_parser = sub.add_parser("gc", help="回收旧版本数据切片")
    gc_parser.add_argument("--retention-days", dest="retention_days", type=int,
                           default=RETENTION_DAYS)
    gc_parser.add_argument("--keep-last", dest="keep_last", type=int,
                           default=KEEP_LAST)
    gc_parser.add_argument("--now-ts", dest="now_ts", default=None)
    gc_parser.set_defaults(func=cmd_gc)

    lineage_parser = sub.add_parser("lineage", help="重包链追溯")
    lineage_parser.set_defaults(func=cmd_lineage)

    audit_parser = sub.add_parser("audit", help="全量扫描基准核对")
    audit_parser.set_defaults(func=cmd_audit)

    accounts_parser = sub.add_parser("accounts", help="可复原存储账目")
    accounts_parser.set_defaults(func=cmd_accounts)

    demo_parser = sub.add_parser("demo", help="完整流程演示（重置库后一键运行）")
    demo_parser.set_defaults(func=cmd_demo)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
