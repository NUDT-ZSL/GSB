"""archive_verify 命令行接口。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import coverage_checker, kernel, storage


DEFAULT_DB = "archive_audit.db"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="archive_verify",
        description="古籍扫描批次页级覆盖、归属、调度核验与故障迁移裁决内核（仅标准库）。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--batches", required=True, help="扫描批次清单 JSON 路径")
    common.add_argument("--replicas", required=True, help="集群节点副本分布 JSON 路径")
    common.add_argument("--tasks", required=True, help="扫描处理任务调度记录 JSON 路径")
    common.add_argument("--events", required=True, help="节点故障/恢复事件 JSON 路径")
    common.add_argument("--db", default=DEFAULT_DB, help=f"SQLite 数据库路径（默认 {DEFAULT_DB}）")

    run_parser = subparsers.add_parser(
        "run", parents=[common], help="全量核验并按批次原子提交；中断后可续跑"
    )
    run_parser.add_argument("--output", help="可选：将完整查询视图报告写入 JSON 文件")
    run_parser.add_argument(
        "--crash-after",
        type=int,
        default=0,
        help=argparse.SUPPRESS,
    )
    run_parser.add_argument(
        "--resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="存在同输入的未完成运行时从已提交批次之后继续（默认开启）",
    )

    inc_parser = subparsers.add_parser(
        "incremental-check",
        aliases=["recompute-incremental"],
        parents=[common],
        help="仅重算受影响批次区间，并与全量重算逐字段比对",
    )
    inc_parser.add_argument(
        "--affected",
        action="append",
        default=[],
        help="受影响批次 ID，可重复或使用逗号分隔",
    )
    inc_parser.add_argument("--range", dest="range_expr", help="批次 ID 区间，格式 START:END（按批次标识字典序）")
    inc_parser.add_argument(
        "--trigger-event-id",
        action="append",
        default=[],
        help="副本变化或节点故障事件 ID，可重复；据此推导受影响批次",
    )
    inc_parser.add_argument(
        "--apply",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="将增量结果按批次事务写入 SQLite（默认写入；--no-apply 仅比对）",
    )
    inc_parser.add_argument("--report", help="可选：将比对报告写入 JSON 文件")

    check_parser = subparsers.add_parser(
        "coverage-check", help="运行独立副本覆盖检查器并比对主归属视图"
    )
    check_parser.add_argument("--batches", required=True)
    check_parser.add_argument("--replicas", required=True)
    check_parser.add_argument("--db", default=DEFAULT_DB)
    check_parser.add_argument("--report", help="可选：差异报告输出路径")
    check_parser.add_argument("--no-write-db", action="store_true", help="不写入检查结果表")

    query_parser = subparsers.add_parser("query", help="按批次或集群查询本地核验视图")
    query_parser.add_argument("--db", default=DEFAULT_DB)
    query_parser.add_argument("--batch", help="批次标识")
    query_parser.add_argument("--cluster", help="集群标识")
    query_parser.add_argument("--format", choices=("text", "json"), default="text")
    query_parser.add_argument("--show-pages", action="store_true", help="显示完整页号清单")

    conflicts_parser = subparsers.add_parser(
        "conflicts", help="按批次、任务标识稳定排序列出调度冲突清单"
    )
    conflicts_parser.add_argument("--db", default=DEFAULT_DB)
    conflicts_parser.add_argument("--batch", help="仅列出指定批次")
    conflicts_parser.add_argument("--format", choices=("text", "json"), default="text")

    advice_parser = subparsers.add_parser(
        "recommendations", help="列出当前 SQLite 中的故障迁移裁决建议"
    )
    advice_parser.add_argument("--db", default=DEFAULT_DB)
    advice_parser.add_argument("--cluster", help="仅列出目标或回滚集群相关建议")
    advice_parser.add_argument("--format", choices=("text", "json"), default="text")

    return parser


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _load_inputs(args: argparse.Namespace) -> tuple[list[dict[str, Any]], ...]:
    batches = kernel.normalize_batches(kernel.load_json(args.batches))
    replicas = kernel.normalize_replicas(kernel.load_json(args.replicas))
    tasks = kernel.normalize_tasks(kernel.load_json(args.tasks))
    events = kernel.normalize_events(kernel.load_json(args.events))
    return batches, replicas, tasks, events


def cmd_run(args: argparse.Namespace) -> int:
    batches, replicas, tasks, events = _load_inputs(args)
    fingerprint = storage.file_fingerprint(
        [args.batches, args.replicas, args.tasks, args.events]
    )
    conn = storage.connect(args.db)
    try:
        run_id = storage.new_run_id("RUN")
        resumed_committed = 0
        if args.resume:
            resumable = storage.find_resumable_verify_run(conn, fingerprint)
            if resumable:
                run_id = resumable
                resumed_committed = len(storage.committed_batch_ids(conn, run_id))
        if resumed_committed == 0:
            storage.create_run(conn, run_id, "verify", fingerprint, len(batches))

        committed = storage.committed_batch_ids(conn, run_id)
        pending_batches = [batch for batch in batches if batch["batch_id"] not in committed]
        analysis = kernel.analyze(
            batches,
            replicas,
            tasks,
            events,
            only_batch_ids={batch["batch_id"] for batch in pending_batches},
        ) if pending_batches else {"batch_results": {}}

        sequence = {batch["batch_id"]: index + 1 for index, batch in enumerate(batches)}
        newly_committed = 0
        for batch in pending_batches:
            result = analysis["batch_results"][batch["batch_id"]]
            storage.persist_batch_result(
                conn,
                run_id,
                result,
                sequence[batch["batch_id"]],
                fingerprint,
            )
            newly_committed += 1
            committed_count = len(storage.committed_batch_ids(conn, run_id))
            storage.update_run_progress(conn, run_id, committed_count)
            if args.crash_after and newly_committed >= args.crash_after:
                _print_json(
                    {
                        "status": "interrupted",
                        "run_id": run_id,
                        "committed_batches": committed_count,
                        "remaining_batches": len(batches) - committed_count,
                        "message": "模拟中断；下次运行将从同一 run 的已提交批次之后继续。",
                        "db_path": str(Path(args.db).resolve()),
                    }
                )
                return 2

        current_batch_ids = {batch["batch_id"] for batch in batches}
        stale_batch_ids = sorted(storage.all_batch_ids(conn) - current_batch_ids)
        deletion_results = []
        for offset, batch_id in enumerate(stale_batch_ids, start=len(batches) + 1):
            deletion_results.append(
                storage.delete_batch_result(
                    conn, run_id, batch_id, offset, fingerprint
                )
            )

        total_committed = len(storage.committed_batch_ids(conn, run_id))
        storage.complete_run(conn, run_id, len(batches), total_committed)
        summary = storage.db_summary(conn)
        report = {
            "status": "completed",
            "run_id": run_id,
            "input_fingerprint": fingerprint,
            "resumed_committed_before_run": resumed_committed,
            "newly_committed": newly_committed,
            "deleted_batch_ids": stale_batch_ids,
            "deletion_results": deletion_results,
            "summary": summary,
            "db_path": str(Path(args.db).resolve()),
        }
        if args.output:
            full_views = [
                storage.query_batch(conn, batch["batch_id"]) for batch in batches
            ]
            kernel.dump_json({"run": report, "batches": full_views}, args.output)
        _print_json(report)
        return 0
    finally:
        conn.close()


def _parse_affected_selection(
    args: argparse.Namespace,
    batches: list[dict[str, Any]],
    replicas: list[dict[str, Any]],
    events: list[dict[str, Any]],
    full_analysis: dict[str, Any],
    known_db_batch_ids: set[str] | None = None,
) -> list[str]:
    batch_ids = [batch["batch_id"] for batch in batches]
    known_ids = set(batch_ids) | set(known_db_batch_ids or set())
    selected: set[str] = set()

    for raw_value in args.affected:
        for batch_id in (part.strip() for part in raw_value.split(",")):
            if batch_id:
                selected.add(batch_id)

    if args.range_expr:
        if ":" not in args.range_expr:
            raise ValueError("--range 必须使用 START:END 格式")
        start, end = args.range_expr.split(":", 1)
        start, end = start.strip(), end.strip()
        selected.update(batch_id for batch_id in batch_ids if start <= batch_id <= end)

    for trigger_id in args.trigger_event_id:
        trigger_id = trigger_id.strip()
        if not trigger_id:
            continue
        if trigger_id in {event["event_id"] for event in events}:
            selected.update(full_analysis["fault_state"]["event_affected_batches"].get(trigger_id, []))
        for record in replicas:
            if record.get("change_event_id") == trigger_id:
                selected.add(record["batch_id"])
        for batch in batches:
            if batch.get("change_event_id") == trigger_id:
                selected.add(batch["batch_id"])

    unknown = sorted(batch_id for batch_id in selected if batch_id not in known_ids)
    if unknown:
        raise ValueError(f"受影响批次标识不存在: {', '.join(unknown)}")
    if not selected:
        raise ValueError("请通过 --affected、--range 或 --trigger-event-id 指定受影响批次区间")
    return sorted(selected, key=str)


def cmd_incremental_check(args: argparse.Namespace) -> int:
    batches, replicas, tasks, events = _load_inputs(args)
    fingerprint = storage.file_fingerprint(
        [args.batches, args.replicas, args.tasks, args.events]
    )
    full_analysis = kernel.analyze(batches, replicas, tasks, events)
    conn = storage.connect(args.db)
    try:
        existing_db_ids = storage.all_batch_ids(conn)
        affected_ids = _parse_affected_selection(
            args, batches, replicas, events, full_analysis, existing_db_ids
        )
        current_batch_ids = {batch["batch_id"] for batch in batches}
        active_affected_ids = [
            batch_id for batch_id in affected_ids if batch_id in current_batch_ids
        ]
        deleted_affected_ids = [
            batch_id for batch_id in affected_ids if batch_id not in current_batch_ids
        ]

        partial_analysis = kernel.analyze(
            batches,
            replicas,
            tasks,
            events,
            only_batch_ids=set(active_affected_ids),
        )
        comparison = kernel.compare_analyses(
            full_analysis, partial_analysis, active_affected_ids
        )
        comparison["trigger_event_ids"] = sorted(
            {trigger.strip() for trigger in args.trigger_event_id if trigger.strip()}
        )

        run_id = None
        applied = False
        deletion_results: list[dict[str, Any]] = []
        if args.apply:
            run_id = storage.new_run_id("INC")
            storage.create_run(
                conn,
                run_id,
                mode="incremental",
                fingerprint=fingerprint,
                total_batches=len(affected_ids),
                affected_batch_ids=affected_ids,
            )
            for seq, batch_id in enumerate(active_affected_ids, start=1):
                result = partial_analysis["batch_results"][batch_id]
                storage.persist_batch_result(
                    conn,
                    run_id,
                    result,
                    seq,
                    fingerprint,
                    extra_trigger_ids=comparison["trigger_event_ids"],
                )
            deletion_offset = len(active_affected_ids)
            for offset, batch_id in enumerate(deleted_affected_ids, start=1):
                deletion_results.append(
                    storage.delete_batch_result(
                        conn,
                        run_id,
                        batch_id,
                        deletion_offset + offset,
                        fingerprint,
                        extra_trigger_ids=comparison["trigger_event_ids"],
                    )
                )
            storage.complete_run(conn, run_id, len(affected_ids), len(affected_ids))
            applied = True

        report = {
            "status": comparison["status"],
            "mode": "incremental_recompute_vs_full",
            "affected_batch_ids": affected_ids,
            "active_affected_batch_ids": active_affected_ids,
            "deleted_affected_batch_ids": deleted_affected_ids,
            "deletion_results": deletion_results,
            "comparison": comparison,
            "applied": applied,
            "run_id": run_id,
            "db_path": str(Path(args.db).resolve()),
        }
        if args.report:
            kernel.dump_json(report, args.report)
        _print_json(report)
        return 1 if comparison["status"] == "mismatch" else 0
    finally:
        conn.close()


def cmd_coverage_check(args: argparse.Namespace) -> int:
    report = coverage_checker.run_check(
        args.batches,
        args.replicas,
        args.db,
        write_db=not args.no_write_db,
    )
    _print_json(report)
    if args.report:
        kernel.dump_json(report, args.report)
    return 1 if report["difference_count"] else 0


def _compress_pages(pages: list[Any]) -> str:
    if not pages:
        return "[]"
    if not all(isinstance(page, int) for page in pages):
        return ", ".join(str(page) for page in pages)
    numbers = sorted(pages)
    ranges: list[str] = []
    start = previous = numbers[0]
    for number in numbers[1:]:
        if number == previous + 1:
            previous = number
            continue
        ranges.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = number
    ranges.append(str(start) if start == previous else f"{start}-{previous}")
    return ", ".join(ranges)


def _render_batch_text(view: dict[str, Any], show_pages: bool) -> str:
    batch = view["batch"]
    lines: list[str] = []
    defect = "是" if batch.get("data_defect") else "否"
    lines.append(
        f"批次 {batch['batch_id']} {batch.get('title') or ''} | 声明页数 {batch.get('declared_page_count')} | 数据缺陷: {defect}"
    )
    if batch.get("defect_reasons"):
        for reason in batch["defect_reasons"]:
            lines.append(f"  缺陷原因: {reason}")
    if batch.get("owner_cluster_id"):
        owner_coverage = next(
            (item for item in view["page_coverage"] if item["cluster_id"] == batch["owner_cluster_id"]),
            None,
        )
        coverage_text = ""
        if owner_coverage:
            coverage_text = (
                f"，覆盖 {owner_coverage['covered_page_count']}/{owner_coverage['declared_page_count']}"
                f"（{owner_coverage['completeness'] * 100:.1f}%）"
            )
        lines.append(
            f"归属集群: {batch['owner_cluster_id']} | 依据: {batch.get('ownership_basis_label')}"
            f"（{batch.get('ownership_basis')}）{coverage_text}"
        )
    else:
        lines.append("归属集群: 无可用副本")

    lines.append("页级覆盖明细:")
    if not view["page_coverage"]:
        lines.append("  （无副本分布）")
    for metric in view["page_coverage"]:
        effective = (
            f"；故障后可用 {metric['effective_covered_page_count']}/{metric['declared_page_count']}"
            if metric.get("effective_covered_page_count") is not None
            else ""
        )
        lines.append(
            f"  - {metric['cluster_id']}: {metric['covered_page_count']}/{metric['declared_page_count']}"
            f"（{metric['completeness'] * 100:.1f}%），副本总量 {metric['replica_total']}，"
            f"完整={'是' if metric['is_full'] else '否'}，节点={', '.join(metric['node_ids'])}"
            f"{effective}"
        )
        page_field = metric["pages"] if show_pages else metric["pages"]
        lines.append(f"    持有页: {_compress_pages(page_field)}")
        if metric.get("missing_pages"):
            lines.append(f"    声明缺口: {_compress_pages(metric['missing_pages'])}")
        if metric.get("extra_pages"):
            lines.append(f"    范围外页号: {_compress_pages(metric['extra_pages'])}")

    lines.append("调度核验结论（按任务标识排序）:")
    if not view["task_findings"]:
        lines.append("  （无调度记录）")
    for task in view["task_findings"]:
        flag_text = ", ".join(task["conflict_flags"]) if task["conflict_flags"] else "无冲突"
        lines.append(
            f"  - {task['task_id']} -> {task['verdict_label']}（{task['verdict']}）"
            f"；执行集群={task['cluster_id']}，状态={task['task_status']}，"
            f"进度={task['progress_pages']}，冲突={flag_text}"
        )
        lines.append(f"    依据: {task['reason']}")
        if task.get("recommended_cluster_id"):
            lines.append(f"    建议集群: {task['recommended_cluster_id']}")

    if view.get("fault_impact"):
        impact = view["fault_impact"]
        lines.append("故障影响:")
        lines.append(f"  触发事件: {', '.join(impact['trigger_event_ids']) or '无'}")
        lines.append(f"  掉线节点: {', '.join(impact['offline_nodes']) or '无'}")
        lines.append(f"  故障集群: {', '.join(impact['faulty_clusters']) or '无'}")
        for path in impact["paths"]:
            details = ", ".join(
                f"{key}={value}"
                for key, value in path.items()
                if key not in ("type", "event_id")
            )
            lines.append(
                f"  影响路径: {path['type']}；事件={path.get('event_id') or '无'}；{details}"
            )

    recommendation = view.get("recommendation")
    lines.append("迁移建议:")
    if not recommendation:
        lines.append("  （无受故障触发的迁移建议；健康批次不生成建议）")
    else:
        lines.append(
            f"  - {recommendation['action_label']}（{recommendation['action']}）"
            f" -> 目标集群={recommendation.get('target_cluster_id') or '无'}"
        )
        lines.append(f"    缺口页: {_compress_pages(recommendation['gap_pages'])}")
        lines.append(f"    触发事件: {', '.join(recommendation['trigger_event_ids'])}")
        lines.append(f"    裁决说明: {recommendation['rationale']}")

    lines.append("历史变更记录:")
    if not view["history"]:
        lines.append("  （暂无）")
    for item in view["history"]:
        triggers = item.get("trigger_event_ids") or []
        lines.append(
            f"  - {item['changed_at']} #{item['history_id']} {item['change_kind']} "
            f"字段={', '.join(item['changed_fields'])} 触发={', '.join(triggers) or '无事件标识'}"
        )
    return "\n".join(lines)


def _render_cluster_text(view: dict[str, Any], show_pages: bool) -> str:
    cluster_id = view["cluster_id"]
    lines = [f"集群查询: {cluster_id}"]
    lines.append(f"归属该集群的批次: {', '.join(row['batch_id'] for row in view['owned_batches']) or '无'}")
    lines.append("页级覆盖明细:")
    if not view["coverage_batches"]:
        lines.append("  （该集群无副本分布）")
    for metric in view["coverage_batches"]:
        lines.append(
            f"  - 批次 {metric['batch_id']}: {metric['covered_page_count']}/{metric['declared_page_count']}"
            f"（{metric['completeness'] * 100:.1f}%），完整={'是' if metric['is_full'] else '否'}，"
            f"批次归属={metric['owner_cluster_id']}"
        )
        if show_pages:
            lines.append(f"    持有页: {_compress_pages(metric['pages'])}")
    lines.append("相关迁移建议:")
    if not view["recommendations"]:
        lines.append("  （无）")
    for rec in view["recommendations"]:
        lines.append(
            f"  - 批次 {rec['batch_id']}: {rec['action_label']} -> {rec.get('target_cluster_id')}"
            f"；缺口 {_compress_pages(rec.get('gap_pages', []))}"
            f"；事件 {', '.join(rec.get('trigger_event_ids', [])) or '无'}"
        )
    lines.append("相关历史变更:")
    if not view["history"]:
        lines.append("  （暂无）")
    for item in view["history"]:
        lines.append(
            f"  - 批次 {item['batch_id']} {item['changed_at']} #{item['history_id']} "
            f"{item['change_kind']} 触发={', '.join(item.get('trigger_event_ids') or []) or '无'}"
        )
    return "\n".join(lines)


def cmd_query(args: argparse.Namespace) -> int:
    if not args.batch and not args.cluster:
        raise ValueError("query 必须提供 --batch 或 --cluster")
    conn = storage.connect(args.db, read_only=True)
    try:
        if args.batch:
            view = storage.query_batch(conn, args.batch)
            if view is None:
                print(f"未找到批次: {args.batch}", file=sys.stderr)
                return 1
            if args.format == "json":
                _print_json(view)
            else:
                print(_render_batch_text(view, args.show_pages))
        else:
            view = storage.query_cluster(conn, args.cluster or "")
            if args.format == "json":
                _print_json(view)
            else:
                print(_render_cluster_text(view, args.show_pages))
        return 0
    finally:
        conn.close()


def cmd_conflicts(args: argparse.Namespace) -> int:
    conn = storage.connect(args.db, read_only=True)
    try:
        sql = "SELECT * FROM task_findings WHERE conflict_flags_json <> '[]'"
        params: list[Any] = []
        if args.batch:
            sql += " AND batch_id = ?"
            params.append(args.batch)
        sql += " ORDER BY batch_id, task_id"
        rows = [dict(row) for row in conn.execute(sql, params)]
        for row in rows:
            row["conflict_flags"] = json.loads(row["conflict_flags_json"])
            row["reason_codes"] = json.loads(row["reason_codes_json"])
        if args.format == "json":
            _print_json({"count": len(rows), "conflicts": rows})
            return 0
        print(f"调度冲突清单（{len(rows)} 项，按批次标识、任务标识排序）:")
        if not rows:
            print("  无冲突任务")
        for task in rows:
            print(
                f"  - {task['batch_id']} / {task['task_id']}: {task['verdict_label']} "
                f"({task['verdict']})；执行集群={task['cluster_id']}；"
                f"冲突={', '.join(task['conflict_flags'])}"
            )
            print(f"    建议集群={task.get('recommended_cluster_id') or '无'}；依据={task['reason']}")
        return 0
    finally:
        conn.close()


def cmd_recommendations(args: argparse.Namespace) -> int:
    conn = storage.connect(args.db, read_only=True)
    try:
        sql = "SELECT * FROM migration_recommendations"
        params: list[Any] = []
        if args.cluster:
            sql += " WHERE target_cluster_id = ? OR rollback_cluster_id = ?"
            params.extend([args.cluster, args.cluster])
        sql += " ORDER BY batch_id"
        rows = [dict(row) for row in conn.execute(sql, params)]
        for row in rows:
            for key in (
                "target_gap_pages_json",
                "gap_pages_json",
                "missing_pages_json",
                "trigger_event_ids_json",
                "details_json",
            ):
                if row.get(key):
                    row[key.removesuffix("_json")] = json.loads(row[key])
        if args.format == "json":
            _print_json({"count": len(rows), "recommendations": rows})
            return 0
        print(f"迁移建议清单（{len(rows)} 项，健康批次不写入此表）:")
        if not rows:
            print("  无待处置建议")
        for rec in rows:
            print(
                f"  - {rec['batch_id']}: {rec['action_label']}（{rec['action']}）"
                f" -> {rec.get('target_cluster_id') or '无'}"
            )
            print(
                f"    缺口页={_compress_pages(rec.get('gap_pages', []))}；触发事件="
                f"{', '.join(rec.get('trigger_event_ids', [])) or '无'}"
            )
            print(f"    {rec.get('rationale') or ''}")
        return 0
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return cmd_run(args)
        if args.command in ("incremental-check", "recompute-incremental"):
            return cmd_incremental_check(args)
        if args.command == "coverage-check":
            return cmd_coverage_check(args)
        if args.command == "query":
            return cmd_query(args)
        if args.command == "conflicts":
            return cmd_conflicts(args)
        if args.command == "recommendations":
            return cmd_recommendations(args)
        parser.error(f"未知命令: {args.command}")
        return 2
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
