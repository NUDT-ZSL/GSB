from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

from .auditor import audit_run
from .generator import PRESETS, generate_workload
from .io_utils import iter_json_rows, write_json
from .kernel import run_kernel


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def cmd_generate(args: argparse.Namespace) -> int:
    info = generate_workload(
        args.out,
        scale=args.scale,
        seed=args.seed,
        messages=args.messages,
        partitions=args.partitions,
        groups_count=args.groups,
        duration_min=args.duration_min,
        scenario=args.scenario,
        round_interval_ms=args.round_interval_ms,
    )
    _print_json(info)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    summary = run_kernel(
        args.input,
        args.output,
        memory_profile=args.profile,
        timeline_interval_ms=args.timeline_interval_ms,
        round_interval_ms=args.round_interval_ms,
        keep_state_db=not args.no_state_db,
    )
    report = audit_run(args.output, args.input, stress=args.stress)
    write_report(Path(args.output), summary, report)
    _print_json({"summary": summary, "validation": _compact_report(report)})
    if args.require_acceptance and not report["passed"]:
        return 2
    return 0 if report["core_passed"] else 2


def cmd_validate(args: argparse.Namespace) -> int:
    report = audit_run(args.output, args.input, stress=args.stress)
    _print_json(_compact_report(report))
    return 0 if report["passed"] else 2


def cmd_demo(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    output_dir = Path(args.output)
    generation = generate_workload(
        data_dir,
        scale=args.scale,
        seed=args.seed,
        messages=args.messages,
        partitions=args.partitions,
        groups_count=args.groups,
        duration_min=args.duration_min,
        scenario=args.scenario or ("stress" if args.stress else None),
    )
    summary = run_kernel(
        data_dir,
        output_dir,
        memory_profile=args.profile,
        timeline_interval_ms=args.timeline_interval_ms,
        round_interval_ms=args.round_interval_ms,
        keep_state_db=False,
    )
    report = audit_run(output_dir, data_dir, stress=args.stress or args.scale == "stress")
    write_report(output_dir, summary, report, generation=generation)
    payload = {"generation": generation, "summary": summary, "validation": report}
    write_json(output_dir / "acceptance.json", payload)
    _print_json({"generation": generation, "validation": _compact_report(report)})
    return 0 if report["passed"] else 2


def cmd_query(args: argparse.Namespace) -> int:
    output = Path(args.output)
    if args.kind == "rounds":
        path = output / "round_decisions.csv"
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            count = 0
            for row in reader:
                if args.group and row["group_id"] != args.group:
                    continue
                if args.round is not None and int(row["round"]) != args.round:
                    continue
                print(json.dumps(row, ensure_ascii=False, default=str))
                count += 1
                if args.limit and count >= args.limit:
                    break
    elif args.kind == "deliveries":
        path = output / "delivery_records.jsonl"
        count = 0
        for row in iter_json_rows(path):
            if args.group and row.get("group_id") != args.group:
                continue
            if args.partition and row.get("partition") != args.partition:
                continue
            if args.message_type and row.get("message_type") != args.message_type:
                continue
            print(json.dumps(row, ensure_ascii=False))
            count += 1
            if args.limit and count >= args.limit:
                break
    elif args.kind == "curve":
        path = output / ("group_backlog_curve.csv" if args.group and not args.partition else "backlog_curve.csv")
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            count = 0
            for row in reader:
                if args.group and row.get("group_id") != args.group:
                    continue
                if args.partition and row.get("partition") != args.partition:
                    continue
                print(json.dumps(row, ensure_ascii=False))
                count += 1
                if args.limit and count >= args.limit:
                    break
    elif args.kind == "rollback":
        for row in iter_json_rows(output / "rollback_reconciliation.jsonl"):
            if args.group and row.get("group_id") != args.group:
                continue
            print(json.dumps(row, ensure_ascii=False))
    return 0


def _compact_report(report: dict[str, Any]) -> dict[str, Any]:
    return {
        key: report[key]
        for key in ("passed", "core_passed", "mode", "counts", "latency", "resource", "combinations", "episodes", "stress", "rollback")
    }


def write_report(
    output_dir: Path,
    summary: dict[str, Any],
    report: dict[str, Any],
    *,
    generation: dict[str, Any] | None = None,
) -> None:
    counts = report.get("counts", {})
    latency = report.get("latency", {})
    resource = report.get("resource", summary.get("resource", {}))
    combinations = report.get("combinations", {})
    lines = [
        "# 投递内核验收报告",
        "",
        f"- 结论：{'通过' if report.get('passed') else '未通过'}（核心账目：{'一致' if report.get('core_passed') else '存在偏差'}）",
        f"- 输入：`{summary.get('input_root', '')}`",
        f"- 输出：`{output_dir}`",
        f"- 轮次：{summary.get('rounds', 0)}；轮间隔：{summary.get('round_interval_ms')} ms；快照间隔：{summary.get('timeline_interval_ms')} ms",
        f"- 进程峰值 RSS：{resource.get('peak_rss_mib', 0)} MiB；内核墙钟：{resource.get('elapsed_wall_s', 0)} s",
        "",
        "## 硬性账目",
        "",
        f"- 积压曲线不一致时刻数：{counts.get('curve_mismatch_moments', 0)}",
        f"- 债务账目偏差组轮数：{counts.get('debt_mismatch_group_rounds', 0)}",
        f"- 重复配额记录轮数：{counts.get('duplicate_quota_records_rounds', 0)}",
        f"- 配额上下限/总槽位违规：{counts.get('quota_cap_violations', 0)} / {counts.get('total_slot_violations_rounds', 0)}",
        f"- 60 秒饥饿窗口数：{counts.get('starvation_windows', 0)}",
        f"- 心跳缺失/超 15 秒：{counts.get('missing_heartbeats', 0)} / {counts.get('stale_heartbeats_over_15s', 0)}",
        f"- 跨分区重复投递：{counts.get('cross_partition_duplicate_messages', 0)}",
        f"- 重复确认事件去重忽略：{counts.get('duplicate_ack_events_ignored', 0)}",
        f"- 回退事件/重开位点：{counts.get('rollback_events', 0)} / {counts.get('rollback_reopened_sites', 0)}",
        "",
        "## 时延与资源组合",
        "",
        f"- 在线判定帧事件 P95：{latency.get('sla_frame_p95_ms', 0)} ms",
        f"- 心跳 P95：{latency.get('heartbeat_p95_ms', 0)} ms",
        f"- 快速组合（P95≤800 ms、RSS≤512 MiB）：{'满足' if combinations.get('fast_512m_p95_800', {}).get('pass') else '不满足'}",
        f"- 紧凑组合（RSS≤384 MiB、P95≤1500 ms）：{'满足' if combinations.get('compact_384m_p95_1500', {}).get('pass') else '不满足'}",
        f"- 压力组合（P95≤2000 ms）：{'满足' if combinations.get('stress_p95_2000', {}).get('pass') else '不适用/不满足'}",
        "",
        "## 积压消退",
        "",
    ]
    episodes = report.get("episodes", {})
    lines.extend([
        f"- 触发组次：{episodes.get('trigger_group_episodes', 0)}",
        f"- 3 分钟内恢复斜率失败组次：{episodes.get('decay_failures', 0)}",
        f"- 10 分钟未降至 50% 以下组次：{episodes.get('half_life_failures', 0)}",
        f"- 持续上升超过 3 分钟组次：{episodes.get('sustained_rise_group_episodes', 0)}",
        "",
        "## 归因回看",
        "",
        "- `round_decisions.csv` 给出每组每轮的公平候选、消退候选、唯一生效配额、债务分子和裁决依据。",
        "- `backlog_curve.csv` 与 `group_backlog_curve.csv` 覆盖全部快照时刻、组和分区。",
        "- `delivery_records.jsonl` 可按 `group_id`、`partition`、`message_id` 回查投递与延迟。",
        "- `rollback_reconciliation.jsonl` 记录每次位点回退影响、重开去重位点数和跨分区保护。",
        "- 时段延迟上升可对照 `arrival_rate_per_s`（入流增加）、配置压力窗口（归档能力下降）和 `selected_policy`/债务（公平压低）。",
        "",
    ])
    if generation:
        lines.extend([
            "## 生成负载",
            "",
            f"- 规模：{generation.get('arrivals', 0)} 条到达；{generation.get('confirmation_events', 0)} 条确认/失败事件",
            f"- 失败注入：{generation.get('failures', 0)}；回退：{generation.get('rollbacks', 0)}；重复确认：{generation.get('duplicate_acks', 0)}",
            "",
        ])
    (output_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="delivery-kernel", description="Deterministic subscription delivery quota kernel")
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate", help="generate a deterministic local workload")
    gen.add_argument("--out", default="bench_data/demo")
    gen.add_argument("--scale", choices=sorted(PRESETS), default="smoke")
    gen.add_argument("--seed", type=int, default=20261212)
    gen.add_argument("--messages", type=int)
    gen.add_argument("--partitions", type=int)
    gen.add_argument("--groups", type=int)
    gen.add_argument("--duration-min", type=int)
    gen.add_argument("--scenario", choices=["normal", "stress", "burst", "edge"])
    gen.add_argument("--round-interval-ms", type=int, default=250)
    gen.set_defaults(func=cmd_generate)

    run = sub.add_parser("run", help="run the kernel on an existing input directory")
    run.add_argument("input")
    run.add_argument("--output", "-o", default="artifacts/run")
    run.add_argument("--profile", choices=["balanced", "fast", "compact"], default="balanced")
    run.add_argument("--timeline-interval-ms", type=int)
    run.add_argument("--round-interval-ms", type=int)
    run.add_argument("--no-state-db", action="store_true")
    run.add_argument("--stress", action="store_true")
    run.add_argument("--require-acceptance", action="store_true")
    run.set_defaults(func=cmd_run)

    validate = sub.add_parser("validate", help="independently recompute hard invariants")
    validate.add_argument("--output", "-o", required=True)
    validate.add_argument("--input", "-i")
    validate.add_argument("--stress", action="store_true")
    validate.set_defaults(func=cmd_validate)

    demo = sub.add_parser("demo", help="generate, run, audit and write acceptance.json")
    demo.add_argument("--data-dir", default="bench_data/demo")
    demo.add_argument("--output", "-o", default="artifacts/demo")
    demo.add_argument("--scale", choices=sorted(PRESETS), default="smoke")
    demo.add_argument("--seed", type=int, default=20261212)
    demo.add_argument("--messages", type=int)
    demo.add_argument("--partitions", type=int)
    demo.add_argument("--groups", type=int)
    demo.add_argument("--duration-min", type=int)
    demo.add_argument("--scenario", choices=["normal", "stress", "burst", "edge"])
    demo.add_argument("--profile", choices=["balanced", "fast", "compact"], default="balanced")
    demo.add_argument("--timeline-interval-ms", type=int)
    demo.add_argument("--round-interval-ms", type=int)
    demo.add_argument("--stress", action="store_true")
    demo.set_defaults(func=cmd_demo)

    query = sub.add_parser("query", help="query accounts from an output directory")
    query.add_argument("kind", choices=["rounds", "deliveries", "curve", "rollback"])
    query.add_argument("--output", "-o", required=True)
    query.add_argument("--group")
    query.add_argument("--partition")
    query.add_argument("--message-type")
    query.add_argument("--round", type=int)
    query.add_argument("--limit", type=int, default=100)
    query.set_defaults(func=cmd_query)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
