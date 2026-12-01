"""命令行入口：模拟 / 独立重算比对 / 线程批处理。

用法：
  python -m handover_sim.cli simulate <交接单.json> [--config ...] [--output r.json] [--db r.db]
  python -m handover_sim.cli check <交接单.json> [--config ...]
  python -m handover_sim.cli batch <文件或目录...> --output-dir reports --db reports/r.db
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from . import __version__
from .independent_recompute import compare_with_report, recompute
from .model import DEFAULT_CONFIG_PATH, load_config, load_handover_file
from .planner import run_manifest
from .storage import run_files_threaded, save_run, open_db, write_report_files, write_reports_json


def _load_config(args: argparse.Namespace) -> dict[str, Any]:
    return load_config(args.config) if args.config else load_config(DEFAULT_CONFIG_PATH)


def _cmd_simulate(args: argparse.Namespace) -> int:
    config = _load_config(args)
    docs = load_handover_file(args.path)
    if not docs:
        print(f"未在 {args.path} 中找到交接单文档（隔离配置文件不是交接单）", file=sys.stderr)
        return 2

    reports = [run_manifest(manifest, config, source=source) for source, manifest in docs]
    for report in reports:
        _print_summary(report)

    if args.output:
        path = write_reports_json(reports, args.output)
        print(f"\nJSON 报告已写入: {path}")

    if args.db:
        conn = open_db(args.db)
        try:
            for report, (source, _manifest) in zip(reports, docs):
                run_id = save_run(conn, report, source=source)
                print(f"SQLite 已保存 run_id={run_id} -> {args.db}")
        finally:
            conn.close()

    if args.check_independent:
        return _crosscheck(docs, config)
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    config = _load_config(args)
    docs = load_handover_file(args.path)
    if not docs:
        print(f"未在 {args.path} 中找到交接单文档", file=sys.stderr)
        return 2
    return _crosscheck(docs, config)


def _crosscheck(docs: list[tuple[str, dict[str, Any]]], config: dict[str, Any]) -> int:
    all_ok = True
    for source, manifest in docs:
        report = run_manifest(manifest, config, source=source)
        rejections = report["validation"]["rejections"]
        manifest_id = report["manifest_id"]
        if rejections:
            print(f"[SKIP] {manifest_id} ({source}) 存在 {len(rejections)} 条声明拒绝，"
                  f"独立重算仅比对合法事务样本；拒绝记录由 unittest 覆盖。")
            continue
        ref = recompute(manifest, config)
        mismatches = compare_with_report(report, ref)
        if mismatches:
            all_ok = False
            print(f"[MISMATCH] {manifest_id} ({source}) 主引擎与独立调度模拟器结果不一致：")
            for mismatch in mismatches:
                print("  - " + mismatch)
        else:
            edge_count = len(report["wait_graph"]["edges"])
            cycle_count = len(report["deadlock"]["cycles"])
            read_count = len(report["read_observations"])
            diff_count = len(report["visibility_differences"])
            print(f"[MATCH] {manifest_id}: 等待边 {edge_count} 条、死锁环 {cycle_count} 个、"
                  f"读观测 {read_count} 条、可见性差异 {diff_count} 项，"
                  f"与独立调度模拟器逐项一致。")
    return 0 if all_ok else 1


def _cmd_batch(args: argparse.Namespace) -> int:
    config = _load_config(args)
    result = run_files_threaded(
        args.paths,
        db_path=args.db,
        config=config,
        max_workers=args.workers,
    )
    if result["errors"]:
        print("部分文件处理失败：", file=sys.stderr)
        for error in result["errors"]:
            print(f"  - {error}", file=sys.stderr)

    written = write_report_files(result["reports"], args.output_dir)
    print(f"线程批处理完成：{result['file_count']} 个文件、{result.get('manifest_count', len(result['reports']))} "
          f"张交接单、{result['thread_count']} 个工作线程、"
          f"{len(result['reports'])} 份报告、{len(result['errors'])} 个错误")
    for path in written:
        print(f"  报告: {path}")
    print(f"  SQLite: {result['db_path']}")
    return 1 if result["errors"] else 0


def _print_summary(report: dict[str, Any]) -> None:
    manifest_id = report["manifest_id"]
    deadlock = report["deadlock"]
    print("=" * 72)
    print(f"交接单 {manifest_id}  {report.get('title') or ''}")
    print(f"来源: {report.get('source') or '<inline>'}")
    print(f"声明拒绝: {len(report['validation']['rejections'])} 条；"
          f"参与模拟事务: {len(report['validation']['valid_txn_ids'])} 个")
    for rejection in report["validation"]["rejections"]:
        print(f"  [REJECT] {rejection['manifest_id']} / {rejection['txn_id']} / "
              f"{rejection['code']}: {rejection['detail']}")

    print(f"锁判定事件: {len(report['lock_verdicts'])} 条")
    for verdict in report["lock_verdicts"]:
        opponent = f" 对手={verdict['opponent_txn']}" if verdict.get("opponent_txn") else ""
        wait = f" 等待={verdict['wait_ms']}ms" if verdict.get("wait_ms") is not None else ""
        print(f"  t={verdict['time_ms']:>4} {verdict['verdict']:<8} "
              f"{verdict['txn_id']:<7} {verdict['mode']} {verdict['resource']}{opponent}{wait}")

    print(f"等待边: {len(report['wait_graph']['edges'])} 条")
    for edge in report["wait_graph"]["edges"]:
        print(f"  {edge['from_txn']} -> {edge['to_txn']} @ {edge['resource']} "
              f"[{edge['since_ms']}..{edge['until_ms']}] wait={edge['wait_ms']}ms "
              f"({edge['outcome']})")

    if deadlock["cycles"]:
        print(f"死锁环（检测时刻 t={deadlock['detected_at_ms']}ms）:")
        for cycle in deadlock["cycles"]:
            print(f"  {cycle['cycle_id']}: 事务={cycle['txns']} 资源={cycle['resources']}")
        print(f"强制回滚集合（严格限定环上）: {deadlock['rollback_set']}")
        for plan_entry in deadlock["rollback_plan"]:
            print(f"  受害者 {plan_entry['txn_id']} (priority={plan_entry['priority']}, "
                  f"{plan_entry['cycle_id']})")
            for action in plan_entry["actions"]:
                print(f"    - {action}")
    else:
        print("死锁环: 无")

    diffs = report["visibility_differences"]
    print(f"读观测: {len(report['read_observations'])} 条；快照/当前读差异: {len(diffs)} 项")
    for diff in diffs:
        print(f"  [{diff['isolation']}] {diff['read_id']} @ {diff['resource']} "
              f"t={diff['at_ms']}: 快照 v{diff['snapshot_version']} -> "
              f"当前 v{diff['current_version']} ({diff['diff_kind']})")

    recommendation = report["recommendations"]
    print("推荐加锁顺序（规范序重放验证）: "
          f"cycle_free={recommendation['recommended_resimulation']['cycle_free_verified']}")
    for fix in recommendation["cycle_fixes"]:
        print(f"  环修复 {fix['cycle_id']} {fix['txn_id']}: "
              f"{fix['declared_cycle_order']} -> {fix['recommended_cycle_order']}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="handover_sim",
        description="实验样本交接单并发事务执行计划 / 行锁模拟 / 死锁检测 / 隔离级别可见性分析",
    )
    parser.add_argument("--version", action="version", version=f"handover-sim {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    simulate = subparsers.add_parser("simulate", help="模拟单个交接单文件（可含批次）")
    simulate.add_argument("path", help="交接单 JSON 文件或批次文件")
    simulate.add_argument("--config", help="隔离级别配置 JSON（默认 samples/isolation_config.json）")
    simulate.add_argument("--output", help="完整报告 JSON 输出路径")
    simulate.add_argument("--db", help="结果持久化 SQLite 路径")
    simulate.add_argument("--check-independent", action="store_true",
                          help="模拟后与独立调度模拟器逐项比对")
    simulate.set_defaults(func=_cmd_simulate)

    check = subparsers.add_parser("check", help="主引擎 vs 独立调度模拟器逐项比对")
    check.add_argument("path")
    check.add_argument("--config")
    check.set_defaults(func=_cmd_check)

    batch = subparsers.add_parser("batch", help="多文件线程并发批处理并写 SQLite")
    batch.add_argument("paths", nargs="+", help="交接单文件或目录")
    batch.add_argument("--config")
    batch.add_argument("--output-dir", default="reports", help="每份交接单报告目录")
    batch.add_argument("--db", default="reports/handover_runs.db", help="SQLite 路径")
    batch.add_argument("--workers", type=int, default=2, help="工作线程数")
    batch.set_defaults(func=_cmd_batch)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
