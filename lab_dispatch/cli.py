import argparse
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Sequence

from .audit import audit_from_database, audit_idempotency
from .config import ConfigError, ensure_writable_directory, load_config, resolve_path
from .events import load_jsonl
from .generator import generate_events
from .kernel import adjudicate
from .reconcile import SUMMARY_METRICS, ReconciliationError, assert_reconciled
from .reconcile import collect_reconciliation_mismatches, recompute_summary_from_db
from .report import format_table, render_text_report
from .storage import connect_database, persist_result
from .tasks import load_task_manifest
from .verify import verify_database


def _load_inputs(config: dict, args: argparse.Namespace) -> tuple[object, list[dict], Path, Path]:
    tasks_path = getattr(args, "tasks", None) or str(resolve_path(config, "tasks"))
    manifest = load_task_manifest(tasks_path)
    events_path = Path(getattr(args, "events", None) or resolve_path(config, "events"))
    events = load_jsonl(events_path)
    db_path = Path(getattr(args, "db", None) or resolve_path(config, "db"))
    return manifest, events, events_path, db_path


def cmd_generate(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    result = generate_events(config, events_path=args.events, truth_path=args.truth)
    print(f"已生成确定性事件流: {result.events_path}")
    if result.truth_path is not None:
        print(f"已生成生成器真值: {result.truth_path}")
    print(
        f"种子={result.seed} 事件={result.event_count} 请求={result.request_count} "
        f"回执={result.receipt_count} 切换样本={result.switch_case_count}"
    )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    manifest, events, _events_path, db_path = _load_inputs(config, args)
    for rejection in manifest.rejections:
        print(
            f"[任务清单拒绝] 第 {rejection.line_no} 行: "
            f"{'; '.join(rejection.reasons)}; 原始行={json.dumps(rejection.raw_row, ensure_ascii=False, sort_keys=True)}"
        )
    observation = config.get("observation", {})
    observation_start = args.observation_start
    if observation_start is None:
        observation_start = int(observation.get("start", 0))
    observation_end = args.observation_end
    if observation_end is None:
        observation_end = int(observation.get("end", 0)) or None
    boundary = str(config.get("kernel", {}).get("interval_boundary", "half_open"))

    result = adjudicate(
        manifest,
        events,
        observation_start=observation_start,
        observation_end=observation_end,
        interval_boundary=boundary,
    )
    for issue in result.issues:
        print(f"[kernel-issue] {issue}", file=sys.stderr)

    ensure_writable_directory(db_path.parent)
    conn = connect_database(db_path, reset=True)
    try:
        persist_result(conn, config, manifest, result, config_path=args.config)
        assert_reconciled(conn)

        truth_path = resolve_path(config, "truth") if "truth" in config.get("paths", {}) else None
        mismatch_path = (
            resolve_path(config, "verification") if "verification" in config.get("paths", {}) else None
        )
        verification = verify_database(
            conn,
            events,
            manifest,
            command="run",
            truth_path=truth_path,
            mismatch_path=mismatch_path,
        )

        report_text = render_text_report(conn)
        if "report" in config.get("paths", {}):
            report_path = resolve_path(config, "report")
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(report_text, encoding="utf-8")
            print(f"回看报告已写入: {report_path}")
        print(report_text)
        print(
            f"验收: {verification['status']} "
            f"独立核算不一致={verification['independent_mismatch_count']} "
            f"生成器真值不一致={verification['truth_mismatch_count']} "
            f"复算不一致={verification['reconciliation_mismatch_count']}"
        )
        if verification["mismatch_file"]:
            print(f"不一致清单: {verification['mismatch_file']}")
        return 0 if verification["status"] == "PASS" else 1
    finally:
        conn.close()


def cmd_verify(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    manifest, events, _events_path, db_path = _load_inputs(config, args)
    if not db_path.is_file():
        print(f"SQLite 数据库不存在，请先运行 run: {db_path}", file=sys.stderr)
        return 2
    conn = connect_database(db_path, reset=False)
    try:
        truth_path = resolve_path(config, "truth") if "truth" in config.get("paths", {}) else None
        mismatch_path = (
            resolve_path(config, "verification") if "verification" in config.get("paths", {}) else None
        )
        report = verify_database(
            conn,
            events,
            manifest,
            command="verify",
            truth_path=truth_path,
            mismatch_path=mismatch_path,
        )
        if args.format == "json":
            print(
                json.dumps(
                    {
                        "status": report["status"],
                        "independent_mismatch_count": report["independent_mismatch_count"],
                        "truth_mismatch_count": report["truth_mismatch_count"],
                        "reconciliation_mismatch_count": report["reconciliation_mismatch_count"],
                        "mismatches": report["mismatches"],
                        "mismatch_file": report["mismatch_file"],
                    },
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
            )
        else:
            print(f"验收状态: {report['status']}")
            print(
                f"独立幂等核算不一致: {report['independent_mismatch_count']}; "
                f"生成器真值不一致: {report['truth_mismatch_count']}; "
                f"汇总复算不一致: {report['reconciliation_mismatch_count']}"
            )
            for mismatch in report["mismatches"]:
                print(
                    f"- [{mismatch['check_name']}] {mismatch.get('request_id') or ''}: "
                    f"{mismatch['detail']} expected={mismatch['expected']!r} actual={mismatch['actual']!r}"
                )
            if report["mismatch_file"]:
                print(f"不一致清单文件: {report['mismatch_file']}")
        return 0 if report["status"] == "PASS" else 1
    finally:
        conn.close()


def cmd_audit(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    if getattr(args, "db", None):
        db_path = Path(args.db).resolve()
        if not db_path.is_file():
            print(f"SQLite 数据库不存在: {db_path}", file=sys.stderr)
            return 2
        conn = connect_database(db_path, reset=False)
        try:
            rows = audit_from_database(conn)
        finally:
            conn.close()
    else:
        manifest = load_task_manifest(resolve_path(config, "tasks"))
        events = load_jsonl(resolve_path(config, "events"))
        rows = audit_idempotency(events, manifest)
    if args.format == "json":
        print(json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            format_table(
                rows,
                [
                    "request_id", "idempotency_key", "expected_idem_result",
                    "first_node_id", "first_time", "first_receipt_no",
                ],
                limit=args.limit,
            )
        )
    return 0


def cmd_reconcile(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    db_path = resolve_path(config, "db") if not args.db else Path(args.db).resolve()
    if not db_path.is_file():
        print(f"SQLite 数据库不存在，请先运行 run: {db_path}", file=sys.stderr)
        return 2
    conn = connect_database(db_path, reset=False)
    try:
        mismatches = collect_reconciliation_mismatches(conn)
        expected = recompute_summary_from_db(conn)
        if args.format == "json":
            print(json.dumps({"mismatches": mismatches, "recomputed_summary": expected}, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            summary_rows = [{"shard_key": key, **value} for key, value in expected.items()]
            print(format_table(summary_rows, ["shard_key", *SUMMARY_METRICS], limit=len(summary_rows)))
            if mismatches:
                print(f"复算不一致 {len(mismatches)} 项:")
                for item in mismatches:
                    print(f"- {item}")
            else:
                print("汇总、裁决、回执与时间线复算一致。")
        return 0 if not mismatches else 1
    finally:
        conn.close()


def cmd_query(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    db_path = resolve_path(config, "db") if not args.db else Path(args.db).resolve()
    if not db_path.is_file():
        print(f"SQLite 数据库不存在，请先运行 run: {db_path}", file=sys.stderr)
        return 2
    conn = connect_database(db_path, reset=False)
    try:
        shard_clause = " AND shard_key = ?" if args.shard else ""
        params: list[object] = []
        if args.shard:
            params.append(args.shard)

        if args.table == "summary":
            sql = "SELECT * FROM summary ORDER BY shard_key LIMIT ?"
            params.append(args.limit)
            rows = conn.execute(sql, params).fetchall()
            columns = [
                "shard_key", "request_total", "success_count", "duplicate_blocked_count",
                "switch_collision_blocked_count", "qualification_rejected_count",
                "unowned_duration_seconds", "observed_duration_seconds", "timeline_segment_count",
            ]
        elif args.table == "ownership":
            sql = f"SELECT * FROM ownership_current WHERE 1=1{shard_clause} ORDER BY shard_key LIMIT ?"
            params.append(args.limit)
            rows = conn.execute(sql, params).fetchall()
            columns = ["shard_key", "state", "node_id", "lease_generation", "lease_id", "reason_code", "reason_time"]
        elif args.table == "timeline":
            sql = f"""
                SELECT shard_key, segment_start, segment_end, state, node_id, lease_generation,
                       lease_id, previous_node_id, previous_generation, change_time,
                       trigger_event_id, reason_code, reason_time
                FROM ownership_timeline WHERE 1=1{shard_clause}
                ORDER BY shard_key, segment_start, timeline_id LIMIT ?
            """
            params.append(args.limit)
            rows = conn.execute(sql, params).fetchall()
            columns = [
                "shard_key", "segment_start", "segment_end", "state", "node_id",
                "lease_generation", "previous_node_id", "previous_generation", "change_time",
                "trigger_event_id", "reason_code", "reason_time",
            ]
        elif args.table == "interceptions":
            sql = f"""
                SELECT request_id, shard_key, request_time, submit_node_id, interception_type,
                       reason_code, switch_window_start, switch_window_end, winner_request_id,
                       winner_node_id
                FROM interceptions WHERE 1=1{shard_clause}
                ORDER BY request_time, request_id LIMIT ?
            """
            params.append(args.limit)
            rows = conn.execute(sql, params).fetchall()
            columns = [
                "request_id", "shard_key", "request_time", "submit_node_id",
                "interception_type", "reason_code", "switch_window_start",
                "switch_window_end", "winner_request_id", "winner_node_id",
            ]
        elif args.table == "requests":
            sql = f"""
                SELECT request_id, arrival_time, shard_key, task_id, exec_seq, idempotency_key,
                       submit_node_id, idem_check, decision, exec_status
                FROM request_decisions WHERE 1=1{shard_clause}
                ORDER BY arrival_time, request_id LIMIT ?
            """
            params.append(args.limit)
            rows = conn.execute(sql, params).fetchall()
            columns = [
                "request_id", "arrival_time", "shard_key", "task_id", "exec_seq",
                "idempotency_key", "submit_node_id", "idem_check", "decision", "exec_status",
            ]
        elif args.table == "candidates":
            at_clause = " AND evaluated_at = ?" if args.at is not None else ""
            at_params: list[object] = [args.at] if args.at is not None else []
            sql = f"""
                SELECT shard_key, evaluated_at, context, request_id, node_id, rank, priority,
                       alive, supports_shard, included, decision, reason
                FROM candidate_evaluations
                WHERE 1=1{shard_clause}{at_clause}
                ORDER BY evaluated_at, shard_key, COALESCE(rank, 999999), node_id LIMIT ?
            """
            params = params + at_params + [args.limit]
            rows = conn.execute(sql, params).fetchall()
            columns = [
                "shard_key", "evaluated_at", "context", "request_id", "node_id", "rank",
                "priority", "alive", "supports_shard", "included", "decision", "reason",
            ]
        elif args.table == "rejections":
            sql = "SELECT line_no, source_file, reasons_json, raw_row_json FROM task_rejections ORDER BY line_no LIMIT ?"
            params = [args.limit]
            rows = conn.execute(sql, params).fetchall()
            columns = ["line_no", "source_file", "reasons_json", "raw_row_json"]
        elif args.table == "verification-runs":
            sql = """
                SELECT run_id, command, created_at, status, independent_mismatch_count,
                       truth_mismatch_count
                FROM verification_runs ORDER BY run_id DESC LIMIT ?
            """
            rows = conn.execute(sql, [args.limit]).fetchall()
            columns = [
                "run_id", "command", "created_at", "status",
                "independent_mismatch_count", "truth_mismatch_count",
            ]
        else:
            sql = """
                SELECT mismatch_id, run_id, check_name, request_id, detail, expected_json, actual_json
                FROM verification_mismatches ORDER BY mismatch_id DESC LIMIT ?
            """
            rows = conn.execute(sql, [args.limit]).fetchall()
            columns = ["mismatch_id", "run_id", "check_name", "request_id", "detail"]

        print(format_table(rows, columns))
        return 0
    finally:
        conn.close()


def cmd_report(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    db_path = resolve_path(config, "db") if not args.db else Path(args.db).resolve()
    if not db_path.is_file():
        print(f"SQLite 数据库不存在，请先运行 run: {db_path}", file=sys.stderr)
        return 2
    conn = connect_database(db_path, reset=False)
    try:
        print(render_text_report(conn))
        return 0
    finally:
        conn.close()


def cmd_all(args: argparse.Namespace) -> int:
    generate_args = SimpleNamespace(config=args.config, events=None, truth=None)
    rc = cmd_generate(generate_args)
    if rc != 0:
        return rc
    run_args = SimpleNamespace(
        config=args.config,
        events=None,
        tasks=None,
        db=None,
        observation_start=None,
        observation_end=None,
    )
    rc = cmd_run(run_args)
    if rc != 0:
        return rc
    verify_args = SimpleNamespace(config=args.config, format="text")
    return cmd_verify(verify_args)


def cmd_check_env(_args: argparse.Namespace) -> int:
    print(f"Python: {sys.version.replace(chr(10), ' ')}")
    print(f"Executable: {sys.executable}")
    print(f"sqlite3 module: {sqlite3.sqlite_version}")
    print(f"CWD: {Path.cwd()}")
    data_dir = Path.cwd() / "data"
    ensure_writable_directory(data_dir)
    print(f"数据目录可写: {data_dir}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lab_dispatch",
        description="污水化验室补传任务主属裁决、幂等拦截与 SQLite 回看内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default="config/default.json", help="JSON 配置文件路径")

    generate_parser = subparsers.add_parser("generate", parents=[common], help="按种子生成确定性事件流")
    generate_parser.add_argument("--events", help="覆盖 events.jsonl 输出路径")
    generate_parser.add_argument("--truth", help="覆盖真值 JSONL 输出路径")
    generate_parser.set_defaults(func=cmd_generate)

    run_parser = subparsers.add_parser("run", parents=[common], help="装载清单、裁决并持久化")
    run_parser.add_argument("--tasks", help="覆盖任务清单 CSV 路径")
    run_parser.add_argument("--events", help="覆盖事件流 JSONL 路径")
    run_parser.add_argument("--db", help="覆盖 SQLite 数据库路径")
    run_parser.add_argument("--observation-start", type=int, help="逻辑观察起点")
    run_parser.add_argument("--observation-end", type=int, help="逻辑观察终点")
    run_parser.set_defaults(func=cmd_run)

    verify_parser = subparsers.add_parser("verify", parents=[common], help="独立核算与真值逐请求比对")
    verify_parser.add_argument("--format", choices=["text", "json"], default="text")
    verify_parser.set_defaults(func=cmd_verify)

    audit_parser = subparsers.add_parser("audit", parents=[common], help="仅用回执集合复算幂等判定")
    audit_parser.add_argument("--format", choices=["text", "json"], default="text")
    audit_parser.add_argument("--limit", type=int, default=500)
    audit_parser.add_argument("--db", help="从 SQLite 原始事件/回执表独立核算")
    audit_parser.set_defaults(func=cmd_audit)

    reconcile_parser = subparsers.add_parser("reconcile", parents=[common], help="从基础记录复算汇总并对账")
    reconcile_parser.add_argument("--format", choices=["text", "json"], default="text")
    reconcile_parser.add_argument("--db", help="覆盖 SQLite 数据库路径")
    reconcile_parser.set_defaults(func=cmd_reconcile)

    query_parser = subparsers.add_parser("query", parents=[common], help="查询 SQLite 回看记录")
    query_parser.add_argument(
        "table",
        choices=[
            "summary", "ownership", "timeline", "interceptions", "requests",
            "candidates", "rejections", "verification-runs", "mismatches",
        ],
    )
    query_parser.add_argument("--shard", help="按分片键过滤")
    query_parser.add_argument("--at", type=int, help="候选评估逻辑时刻")
    query_parser.add_argument("--db", help="覆盖 SQLite 数据库路径")
    query_parser.add_argument("--limit", type=int, default=500)
    query_parser.set_defaults(func=cmd_query)

    report_parser = subparsers.add_parser("report", parents=[common], help="打印完整文本回看报告")
    report_parser.add_argument("--db", help="覆盖 SQLite 数据库路径")
    report_parser.set_defaults(func=cmd_report)

    all_parser = subparsers.add_parser("all", parents=[common], help="生成、运行、验收一条龙")
    all_parser.set_defaults(func=cmd_all)

    env_parser = subparsers.add_parser("check-env", help="检查 Python/sqlite3/数据目录")
    env_parser.set_defaults(func=cmd_check_env)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ConfigError, FileNotFoundError, ReconciliationError, ValueError, sqlite3.Error, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
