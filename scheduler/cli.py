"""Command-line entry point for the scheduling kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .compare import compare_schedulers
from .engine import Scheduler
from .errors import ValidationError
from .input import (
    _load_json,
    load_config,
    load_changes,
    load_requests,
    merge_requests,
    parse_config_changes,
    parse_requests,
)
from .models import ConfigChange


def _write_json(path: Path, value) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False)
        + "\n",
        encoding="utf-8",
    )


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(
                json.dumps(row, ensure_ascii=False, sort_keys=False) + "\n"
            )


def _markdown_for_result(result: dict, title: str) -> str:
    summary = result["summary"]
    ledger = result["quota_ledger"]
    fairness = result["fairness"]
    lines = [
        f"# {title}",
        "",
        "## 摘要",
        "",
        f"- 请求数：{summary['request_count']}",
        f"- 模拟结束：{summary['simulation_end_ms']} ms",
        f"- 已调度/拒绝：{summary['dispatched']} / {summary['rejected']}",
        f"- 抑制/恢复：{summary['suppression_events']} / "
        f"{summary['recovery_events']}",
        f"- 队列深度阻塞事件：{summary['device_queue_blocking_events']}",
        f"- 饥饿提示：{summary['starvation_alerts']}",
        "",
        "## 租户账目",
        "",
        "| 租户 | 优先级 | 权重 | 收到 | 立即授予 | 配额等待后授予 | "
        "拒绝 | 抑制 | 恢复 | 已调度 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for tenant in ledger["tenants"]:
        lines.append(
            f"| {tenant['tenant_id']} | {tenant['priority']} | "
            f"{tenant['weight']} | {tenant['requests_received']} | "
            f"{tenant['granted_immediate']} | "
            f"{tenant['granted_after_quota_wait']} | "
            f"{tenant['rejected']} | {tenant['suppressed_count']} | "
            f"{tenant['recovered_count']} | {tenant['dispatched']} |"
        )
    lines.extend(
        [
            "",
            "## 公平性",
            "",
            f"- 加权端到端 P50 均值："
            f"{fairness['weighted_delay_mean_ms']} ms",
            f"- 最大加权偏差："
            f"{fairness['weighted_delay_max_abs_deviation_ms']} ms",
            "",
            "| 租户 | 端到端 P50 | 端到端 P95 | 加权端到端 P50 | 偏差 |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    for tenant in fairness["tenants"]:
        lines.append(
            f"| {tenant['tenant_id']} | "
            f"{tenant['end_to_end_p50_ms']} | "
            f"{tenant['end_to_end_p95_ms']} | "
            f"{tenant['weighted_end_to_end_p50_ms']} | "
            f"{tenant['weighted_delay_deviation_ms']} |"
        )
    lines.extend(["", "## 抑制与恢复", ""])
    if not result["suppression_ledger"]:
        lines.append("- 无")
    else:
        for event in result["suppression_ledger"]:
            lines.append(
                f"- {event['at_ms']} ms `{event['tenant_id']}` "
                f"{event['action']}（优先级 {event['priority']}，"
                f"窗口 {event['window_index']}）"
            )
    lines.extend(["", "## 饥饿提示", ""])
    alerts = fairness["starvation_alerts"]
    if not alerts:
        lines.append("- 无")
    else:
        for alert in alerts[:12]:
            lines.append(
                f"- `{alert['tenant_id']}` / `{alert['request_id']}`："
                f"等待 {alert['queue_delay_ms']} ms，"
                f"原因 {alert['reason']}；{alert['detail']}"
            )
        if len(alerts) > 12:
            lines.append(
                f"- 其余 {len(alerts) - 12} 条见 "
                "`fairness_report.json` 的 `starvation_alerts`"
            )
    lines.append("")
    return "\n".join(lines)


def write_scheduler_outputs(scheduler: Scheduler, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    result = scheduler.result()
    _write_jsonl(out_dir / "schedule.jsonl", result["schedule"])
    _write_jsonl(
        out_dir / "request_outcomes.jsonl", result["request_outcomes"]
    )
    _write_json(out_dir / "quota_ledger.json", result["quota_ledger"])
    _write_json(out_dir / "fairness_report.json", result["fairness"])
    _write_json(
        out_dir / "suppression_ledger.json",
        result["suppression_ledger"],
    )
    _write_json(
        out_dir / "device_queue_blocking.json",
        result["device_queue_blocking"],
    )
    _write_json(
        out_dir / "statistics_windows.json", result["statistics_windows"]
    )
    _write_json(out_dir / "config_changes.json", result["config_changes"])
    _write_json(out_dir / "run_summary.json", result["summary"])
    (out_dir / "report.md").write_text(
        _markdown_for_result(result, "调度运行报告"), encoding="utf-8"
    )
    return result


def _parse_adjustment(text: str, config, order: int) -> ConfigChange:
    try:
        tenant_id, remainder = text.split(":", 1)
        field, remainder = remainder.split("=", 1)
        value_text, at_text = remainder.rsplit("@", 1)
        at_ms = int(at_text)
        if field == "priority":
            value = int(value_text)
        else:
            value = float(value_text)
    except (ValueError, TypeError) as exc:
        raise ValidationError(
            [
                f"invalid --adjust '{text}', expected "
                "TENANT:FIELD=VALUE@AT_MS"
            ]
        ) from exc
    parsed = parse_config_changes(
        [
            {
                "tenant_id": tenant_id,
                "field": field,
                "value": value,
                "at_ms": at_ms,
            }
        ],
        config,
    )[0]
    return ConfigChange(
        at_ms=parsed.at_ms,
        tenant_id=parsed.tenant_id,
        field=parsed.field,
        value=parsed.value,
        change_order=order,
    )


def _cmd_validate(args) -> int:
    config = load_config(args.config)
    requests = load_requests(args.requests, config)
    changes = load_changes(args.changes, config)
    print(
        json.dumps(
            {
                "valid": True,
                "tenants": len(config.tenants),
                "requests": len(requests),
                "changes": len(changes),
                "tenant_request_counts": {
                    tenant.tenant_id: sum(
                        1
                        for request in requests
                        if request.tenant_id == tenant.tenant_id
                    )
                    for tenant in config.tenants
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_run(args) -> int:
    config = load_config(args.config)
    requests = load_requests(args.requests, config)
    changes = load_changes(args.changes, config)
    scheduler = Scheduler(config, requests, changes).run()
    result = write_scheduler_outputs(scheduler, Path(args.out_dir))
    print(
        json.dumps(
            {
                "out_dir": str(Path(args.out_dir).resolve()),
                "summary": result["summary"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_incremental(args) -> int:
    config = load_config(args.config)
    base_requests = load_requests(args.base_requests, config)
    known = {tenant.tenant_id for tenant in config.tenants}
    appended_requests = []
    if args.append_requests:
        appended_requests = parse_requests(
            _load_json(args.append_requests), known
        )
    all_requests = merge_requests(
        base_requests, appended_requests, len(base_requests)
    )
    appended_requests = [
        request
        for request in all_requests
        if request.input_order >= len(base_requests)
    ]

    changes = load_changes(args.changes, config)
    change_order = len(changes)
    for index, adjustment in enumerate(args.adjust or []):
        changes.append(
            _parse_adjustment(
                adjustment, config, change_order + index
            )
        )
    changes.sort(key=lambda item: (item.at_ms, item.change_order))

    affected_candidates = [
        request.arrival_ms for request in appended_requests
    ]
    affected_candidates.extend(change.at_ms for change in changes)
    if not affected_candidates:
        raise ValidationError(
            ["incremental mode needs appended requests or a limit adjustment"]
        )
    affected_ms = min(affected_candidates)

    baseline = Scheduler(
        config,
        base_requests,
        changes=[],
        snapshot_at_ms=affected_ms,
    ).run(stop_after_snapshot=True)
    incremental = baseline.clone_for_incremental(
        appended_requests, changes, affected_ms
    ).run()
    full = Scheduler(config, all_requests, changes=changes).run()
    comparison = compare_schedulers(full, incremental, affected_ms)

    root_out = Path(args.out_dir)
    root_out.mkdir(parents=True, exist_ok=True)
    full_result = write_scheduler_outputs(full, root_out / "full")
    incremental_result = write_scheduler_outputs(
        incremental, root_out / "incremental"
    )
    _write_json(root_out / "incremental_compare.json", comparison)
    (root_out / "incremental_compare.md").write_text(
        _markdown_for_comparison(comparison), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "out_dir": str(root_out.resolve()),
                "affected_ms": affected_ms,
                "consistent": comparison["consistent"],
                "first_divergence": comparison["first_divergence"],
                "full_summary": full_result["summary"],
                "incremental_summary": incremental_result["summary"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if comparison["consistent"] else 1


def _markdown_for_comparison(comparison: dict) -> str:
    lines = [
        "# 增量重算与全量重算对照",
        "",
        f"- 受影响时刻：{comparison['affected_ms']} ms",
        f"- 对照请求数：{comparison['checked_requests']}",
        f"- 结果一致：{'是' if comparison['consistent'] else '否'}",
        f"- 增量恢复时刻："
        f"{comparison['incremental_resumed_from_ms']} ms",
        "",
        "## 分段对照",
        "",
    ]
    for name, equal in comparison["sections"].items():
        lines.append(f"- `{name}`：{'一致' if equal else '不一致'}")
    lines.extend(["", "## 首个分歧", ""])
    if comparison["first_divergence"] is None:
        lines.append("- 无")
    else:
        diff = comparison["first_divergence"]
        lines.append(
            f"- 分区 `{diff.get('section')}`，位置 "
            f"`{diff.get('position')}`，请求 "
            f"`{diff.get('request_id')}`，字段 `{diff.get('path')}`"
        )
        lines.append(f"- 全量值：`{diff.get('full')}`")
        lines.append(f"- 增量值：`{diff.get('incremental')}`")
    lines.append("")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m scheduler",
        description="本地多租户块设备配额与公平调度内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser(
        "validate", help="校验声明与请求文件"
    )
    validate.add_argument("--config", required=True)
    validate.add_argument("--requests", required=True)
    validate.add_argument("--changes")
    validate.set_defaults(func=_cmd_validate)

    run = subparsers.add_parser("run", help="从零运行一次调度")
    run.add_argument("--config", required=True)
    run.add_argument("--requests", required=True)
    run.add_argument("--changes")
    run.add_argument("--out-dir", required=True)
    run.set_defaults(func=_cmd_run)

    incremental = subparsers.add_parser(
        "incremental", help="从受影响时刻快照增量重算并对照全量"
    )
    incremental.add_argument("--config", required=True)
    incremental.add_argument("--base-requests", required=True)
    incremental.add_argument("--append-requests")
    incremental.add_argument("--changes")
    incremental.add_argument(
        "--adjust",
        action="append",
        help="TENANT:FIELD=VALUE@AT_MS，可重复",
    )
    incremental.add_argument("--out-dir", required=True)
    incremental.set_defaults(func=_cmd_incremental)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ValidationError as exc:
        print(
            json.dumps(
                {"valid": False, "errors": exc.errors},
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
