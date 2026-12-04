"""Command line interface: load / render / migrate / fault / shaping / query.

Examples (run from the repository root):

    python3 main.py load --reset --json
    python3 main.py render --member L-01
    python3 main.py migrate --json
    python3 main.py fault --json
    python3 main.py query --stream S-2026-007 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .errors import GSBError
from .loader import load_bundle
from . import engine

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SAMPLES_DIR = REPO_ROOT / "samples"
DEFAULT_DB = REPO_ROOT / "gsb_ledger.db"
DEFAULT_REPORT_DIR = REPO_ROOT / "reports"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gsb",
        description="卫星地面站聚合链路哈希映射 / 偏斜 / 最小迁移 / 故障演练 / 优先级整形内核",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=str(DEFAULT_DB), help=f"SQLite 账本路径（默认 {DEFAULT_DB}）")
    common.add_argument("--streams", default=str(DEFAULT_SAMPLES_DIR / "streams.json"),
                        help="流清单 JSON 路径")
    common.add_argument("--members", default=str(DEFAULT_SAMPLES_DIR / "members.json"),
                        help="成员状态 JSON 路径")
    common.add_argument("--faults", default=str(DEFAULT_SAMPLES_DIR / "faults.json"),
                       help="故障事件 JSON 路径")
    common.add_argument("--config", default=str(DEFAULT_SAMPLES_DIR / "config.json"),
                        help="阈值与整形配置 JSON 路径")
    common.add_argument("--json", action="store_true", help="输出结构化 JSON（默认人类可读摘要）")

    sub = parser.add_subparsers(dest="action", required=True)

    p_load = sub.add_parser("load", parents=[common], help="装载并校验输入，完成初始哈希映射与建账")
    p_load.add_argument("--reset", action="store_true", help="删除旧账本后重建（演练推荐）")
    p_load.add_argument("--no-reset", dest="reset", action="store_false", help="保留旧账本并追加新 run")
    p_load.set_defaults(reset=True)
    p_load.add_argument("--report-dir", default=str(DEFAULT_REPORT_DIR), help="规范化表与问题报告目录")

    p_render = sub.add_parser("render", parents=[common], help="渲染哈希区间与逐流映射")
    p_render.add_argument("--member", default=None, help="只渲染指定成员")
    p_render.add_argument("--stream", default=None, help="只渲染指定流")

    p_migrate = sub.add_parser("migrate", parents=[common], help="超阈值最小迁移流搜索与执行")
    p_migrate.add_argument("--member", default=None, help="只处理指定源成员（默认处理全部超阈值成员）")
    p_migrate.add_argument("--dry-run", action="store_true", help="只搜索并记录方案，不更新当前归属")

    p_fault = sub.add_parser("fault", parents=[common], help="故障事件演练与健康权重重映射")
    p_fault.add_argument("--event", default=None, help="只处理故障文件中的指定 event_id")
    p_fault.add_argument("--link", default=None, help="临时注入故障/恢复的链路标识")
    p_fault.add_argument("--type", choices=["fault", "recover"], default="fault",
                         help="与 --link 配合的事件类型（默认 fault）")

    sub.add_parser("shaping", parents=[common], help="对当前归属重算令牌桶整形统计")

    p_query = sub.add_parser("query", parents=[common], help="按流或成员查询历史归属与切换原因")
    p_query.add_argument("--stream", default=None, help="流标识")
    p_query.add_argument("--member", default=None, help="链路标识")

    return parser


def _human_load(result: dict[str, Any]) -> str:
    lines = [
        f"[load] run={result['run_id']} db={result['db_path']}",
        f"  装载流 {result['counts']['streams_loaded']} 条 / 成员 "
        f"{result['counts']['members_loaded']} 条 / 故障事件 "
        f"{result['counts']['fault_events_loaded']} 个；校验问题 "
        f"{result['counts']['validation_issues']} 条 {result['validation_error_codes']}",
        f"  hash_seed={result['seed']} threshold={result['overload_threshold']}",
        "  成员利用率:",
    ]
    for m in result["member_metrics"]:
        lines.append(
            f"    {m['link_id']:6s} cap={m['capacity_mbps']:7.1f} demand={m['demand_mbps']:8.2f} "
            f"util={m['utilization']:.4f} streams={m['stream_count']:2d} health={m['health']}"
        )
    skew = result["skew"]
    lines.append(
        f"  偏斜: max-avg gap={skew['util_gap_max_minus_avg']:.4f} "
        f"(max={skew['max_utilization']:.4f}, avg={skew['avg_utilization']:.4f}); "
        f"流数标准差={skew['stream_count_std']:.3f} (mean={skew['stream_count_mean']:.2f})"
    )
    flagged = [a for a in result["assignments"] if a["assignment_state"] != "assigned"]
    if flagged:
        lines.append("  归属到非健康成员的流（已单独标记，未丢弃）:")
        for a in flagged:
            lines.append(f"    {a['stream_id']} -> {a['link_id']} [{a['assignment_state']}]")
    lines.append("  规范化表已写入 reports/normalized_streams.json 与 reports/normalized_members.json")
    return "\n".join(lines)


def _human_render(result: dict[str, Any]) -> str:
    lines = ["[render] 哈希权重区间:"]
    for seg in result["interval_plan"]["segments"]:
        lines.append(
            f"  {seg['link_id']:6s} weight={seg['weight']:<4} "
            f"[{seg['start']:>20d}, {seg['end']:>20d}) share={seg['share']:.4f}"
        )
    lines.append(f"  逐流归属（{len(result['assignments'])} 条）:")
    for a in result["assignments"]:
        changed = "" if a["current_link_id"] == a["initial_link_id"] else (
            f" initial={a['initial_link_id']}"
        )
        lines.append(
            f"    {a['stream_id']:16s} h={a['hash_value']:>20d} -> {a['current_link_id']:6s} "
            f"p{a['priority']} bw={a['bandwidth_mbps']:<7} state={a['assignment_state']}"
            f"{changed}"
        )
    return "\n".join(lines)


def _human_migrate(result: dict[str, Any]) -> str:
    lines = [f"[migrate] run={result['run_id']} dry_run={result['dry_run']} threshold={result['threshold']}"]
    if not result["plans"]:
        lines.append("  没有超过阈值的成员，无需迁移。")
    for plan in result["plans"]:
        lines.append(
            f"  源 {plan['source_link_id']}: feasible={plan['feasible']} "
            f"min_streams={plan['min_stream_count']}"
        )
        lines.append(f"    结论: {plan['reason']}")
        if not plan["feasible"]:
            lines.append(f"    阻塞码: {plan['blocking'].get('code')} :: {plan['blocking'].get('detail','')}")
        for move in plan["migration_set"]:
            lines.append(
                f"    MOVE {move['stream_id']}: {move['from_link_id']} -> {move['to_link_id']} "
                f"({move['bandwidth_mbps']} Mbps)"
            )
        for lid, state in plan["after_members"].items():
            lines.append(
                f"    after {lid:6s} util={state['utilization']:.4f} "
                f"demand={state['demand_mbps']:.2f} streams={state['stream_count']}"
            )
    if result.get("skew_after"):
        skew = result["skew_after"]
        lines.append(
            f"  迁移后偏斜 gap={skew['util_gap_max_minus_avg']:.4f} "
            f"count_std={skew['stream_count_std']:.3f}"
        )
    return "\n".join(lines)


def _human_fault(result: dict[str, Any]) -> str:
    lines = [f"[fault] run={result['run_id']} 处理事件 {result['processed_events']} 个"]
    for er in result["event_results"]:
        event = er["event"]
        if er["event_type"] == "fault":
            lines.append(
                f"  FAULT {event['event_id']} @ {event['link_id']}: 切换 {er['switch_count']} 条 "
                f"(成功 {er['remapped']}, 无可用池 {er['unmapped']})"
            )
            for flow in er["affected_flows"]:
                lines.append(
                    f"    {flow['stream_id']}: {flow['from_link_id']} -> {flow['to_link_id']}"
                )
        else:
            recovered = er.get("recovered_link_id", event.get("link_id"))
            lines.append(
                f"  RECOVER {event['event_id']} @ {recovered}: "
                f"标记 pending_return，保持 {len(er['held_streams'])} 条已迁移流不回抢"
            )
            for sid in er["held_streams"]:
                lines.append(f"    hold {sid}")
    skew = result["skew_after"]
    lines.append(
        f"  故障后偏斜 gap={skew['util_gap_max_minus_avg']:.4f} count_std={skew['stream_count_std']:.3f}"
    )
    return "\n".join(lines)


def _human_shaping(result: dict[str, Any]) -> str:
    lines = [f"[shaping] run={result['run_id']} stage={result['stage']}"]
    for row in result["shaping"]["rows"]:
        cap = row.get("loss_cap")
        cap_text = f" cap<={cap}" if cap is not None else ""
        ok = "OK" if row["within_loss_cap"] else "OVER-CAP"
        lines.append(
            f"  {row['link_id']:6s} p{row['priority']}({row['priority_name']:6s}) "
            f"rate={row['token_rate_bps']:>10d}B/s bucket={row['bucket_capacity_bytes']:>9d}B "
            f"q_end={row['queue_depth_bytes']:>9d} q_max={row['queue_depth_max_bytes']:>9d} "
            f"drop={row['drop_rate']:.5f} [{ok}{cap_text}]"
        )
    for total in result["shaping"]["member_totals"]:
        lines.append(
            f"  {total['link_id']:6s} peak_period_sent={total['max_period_sent_bytes']:.2f}B "
            f"cap/period={total['cap_per_period_bytes']:.2f}B within={total['within_capacity']}"
        )
    return "\n".join(lines)


def _human_query(result: dict[str, Any]) -> str:
    lines = [f"[query] {result.get('query_type', 'overview')}"]
    if result.get("current"):
        cur = result["current"]
        lines.append(
            f"  current: {cur['stream_id']} -> {cur['current_link_id']} "
            f"state={cur['assignment_state']} stage={cur['updated_stage']}"
        )
    if result.get("runtime"):
        lines.append(f"  runtime: {result['runtime']}")
    for event in result.get("ownership_history", []):
        lines.append(
            f"    #{event['ledger_id']} {event['created_at']} {event['stage']}/{event['action']} "
            f"{event['stream_id']}: {event['from_link_id']} -> {event['to_link_id']} "
            f"reason={event['reason']}"
        )
    for switch in result.get("fault_switches", []):
        lines.append(
            f"    SWITCH {switch['event_id']} {switch['stream_id']}: "
            f"{switch['from_link_id']} -> {switch['to_link_id']} ({switch['reason']})"
        )
    for item in result.get("migration_records", []):
        lines.append(
            f"    MIG {item['migration_id']} {item['stream_id']}: "
            f"{item['from_link_id']} -> {item['to_link_id']}"
        )
    if result.get("table_counts"):
        lines.append(f"  table_counts={result['table_counts']}")
    return "\n".join(lines)


HUMAN_RENDERERS = {
    "load": _human_load,
    "render": _human_render,
    "migrate": _human_migrate,
    "fault": _human_fault,
    "shaping": _human_shaping,
    "query": _human_query,
}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        bundle = load_bundle(
            args.streams, args.members, args.faults, args.config
        )
        if args.action == "load":
            result = engine.run_load(
                bundle, args.db, reset=args.reset, report_dir=args.report_dir
            )
        elif args.action == "render":
            result = engine.run_render(
                bundle, args.db, member_id=args.member, stream_id=args.stream
            )
        elif args.action == "migrate":
            result = engine.run_migrate(
                bundle, args.db, member_id=args.member, dry_run=args.dry_run
            )
        elif args.action == "fault":
            result = engine.run_fault(
                bundle, args.db,
                event_id=args.event,
                adhoc_link=args.link,
                adhoc_type=args.type,
            )
        elif args.action == "shaping":
            result = engine.run_shaping(bundle, args.db)
        elif args.action == "query":
            if args.stream and args.member:
                parser.error("--stream 与 --member 只能二选一")
            result = engine.run_query(args.db, stream_id=args.stream, member_id=args.member)
        else:  # pragma: no cover
            parser.error(f"未知动作 {args.action}")
            return 2
    except GSBError as exc:
        print(f"[GSB ERROR] {exc}", file=sys.stderr)
        return 3
    except ValueError as exc:
        print(f"[GSB ERROR] 配置或数据取值错误: {exc}", file=sys.stderr)
        return 3
    except FileNotFoundError as exc:
        print(f"[GSB ERROR] 输入文件不存在: {exc}", file=sys.stderr)
        return 4

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print(HUMAN_RENDERERS[args.action](result))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
