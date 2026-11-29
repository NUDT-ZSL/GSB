"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from .generator import generate_project
from .loader import load_project
from .model import PoolConfig, seconds_to_ticks
from .report import build_invalid_report, build_valid_report


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("必须是大于等于 1 的整数")
    return parsed


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("必须是非负整数")
    return parsed


def _non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0 or parsed != parsed or parsed in (float("inf"), float("-inf")):
        raise argparse.ArgumentTypeError("必须是非负有限数值")
    return parsed


def _positive_float(value: str) -> float:
    parsed = float(value)
    if parsed <= 0 or parsed != parsed or parsed in (float("inf"), float("-inf")):
        raise argparse.ArgumentTypeError("必须是大于 0 的有限数值")
    return parsed


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ticket_proxy.py",
        description=(
            "确定性生成票务代理工程，推进连接池与核验实例，输出逐请求明细、"
            "超时归因、增量/全量逐请求比对和入口×请求类型账目。"
        ),
    )
    parser.add_argument("--seed", type=int, default=20261130, help="生成器随机种子")
    parser.add_argument("--request-count", type=_positive_int, default=60)
    parser.add_argument("--entrances", type=_positive_int, default=3)
    parser.add_argument("--gates-per-entrance", type=_positive_int, default=3)
    parser.add_argument("--instances", dest="instance_count", type=_positive_int, default=4)
    parser.add_argument("--outage-count", type=_non_negative_int, default=2)

    parser.add_argument(
        "--max-idle-connections",
        "--max-idle",
        dest="max_idle_connections",
        type=_positive_int,
        default=None,
        help="连接池连接上限（题目语境中的最大空闲连接参数）",
    )
    parser.add_argument(
        "--max-concurrent-per-connection",
        "--max-concurrent",
        dest="max_concurrent_per_connection",
        type=_positive_int,
        default=None,
        help="每条连接允许的并发请求数",
    )
    parser.add_argument(
        "--idle-timeout",
        "--idle-timeout-seconds",
        dest="idle_timeout_seconds",
        type=_non_negative_float,
        default=None,
        help="连接空闲回收秒数",
    )
    parser.add_argument(
        "--verify-deadline",
        "--verify-deadline-seconds",
        dest="verify_deadline_seconds",
        type=_positive_float,
        default=None,
        help="扫码核验时限秒数",
    )
    parser.add_argument(
        "--reroute-penalty",
        "--reroute-penalty-seconds",
        dest="reroute_penalty_seconds",
        type=_non_negative_float,
        default=None,
        help="每次瞬断转投额外引入的秒数",
    )

    parser.add_argument(
        "--project",
        type=Path,
        default=None,
        help="装载外部 JSON 工程；缺省时由 seed 生成",
    )
    parser.add_argument(
        "--dump-project",
        type=Path,
        default=None,
        help="把本次使用的工程真值写入 JSON 文件",
    )
    parser.add_argument("--output", "-o", type=Path, default=None, help="同时写入结果 JSON")
    parser.add_argument("--compact", action="store_true", help="输出单行 JSON")

    parser.add_argument(
        "--no-incremental",
        action="store_true",
        help="不做参数变更；增量结果与全量重算仍逐请求比对",
    )
    parser.add_argument(
        "--change-at",
        type=_non_negative_float,
        default=None,
        help="参数/健康状态变更生效的逻辑秒数；显式变更缺省为 0",
    )
    parser.add_argument("--change-max-idle-connections", type=_positive_int, default=None)
    parser.add_argument(
        "--change-max-concurrent-per-connection",
        type=_positive_int,
        default=None,
    )
    parser.add_argument(
        "--change-idle-timeout",
        dest="change_idle_timeout_seconds",
        type=_non_negative_float,
        default=None,
    )
    parser.add_argument(
        "--change-verify-deadline",
        dest="change_verify_deadline_seconds",
        type=_positive_float,
        default=None,
    )
    parser.add_argument(
        "--change-reroute-penalty",
        dest="change_reroute_penalty_seconds",
        type=_non_negative_float,
        default=None,
    )
    parser.add_argument(
        "--change-instance-health",
        action="append",
        default=[],
        metavar="INSTANCE=up|down",
        help="变更指定实例健康状态，可重复",
    )
    return parser


def _load_project_data(args: argparse.Namespace) -> tuple[Any, str, int | None]:
    if args.project is None:
        data = generate_project(
            args.seed,
            request_count=args.request_count,
            entrance_count=args.entrances,
            gates_per_entrance=args.gates_per_entrance,
            instance_count=args.instance_count,
            outage_count=args.outage_count,
        )
        _apply_initial_overrides(data, args)
        return data, "<generated>", args.seed

    source = str(args.project)
    try:
        data = json.loads(args.project.read_text(encoding="utf-8"))
    except OSError as exc:
        return {
            "_load_error": f"无法读取工程文件: {exc}",
            "requests": [],
        }, source, None
    except json.JSONDecodeError as exc:
        return {
            "_load_error": f"工程 JSON 解析失败: {exc}",
            "requests": [],
        }, source, None
    seed = data.get("seed") if isinstance(data, dict) and isinstance(data.get("seed"), int) else None
    if isinstance(data, dict):
        _apply_initial_overrides(data, args)
    return data, source, seed


def _apply_initial_overrides(data: dict[str, Any], args: argparse.Namespace) -> None:
    policy = data.setdefault("reuse_policy", {})
    overrides = {
        "max_idle_connections": args.max_idle_connections,
        "max_concurrent_per_connection": args.max_concurrent_per_connection,
        "idle_timeout_seconds": args.idle_timeout_seconds,
        "verify_deadline_seconds": args.verify_deadline_seconds,
        "reroute_penalty_seconds": args.reroute_penalty_seconds,
    }
    for key, value in overrides.items():
        if value is not None:
            policy[key] = value


def _parse_health_overrides(
    raw_values: list[str],
    project: Any,
) -> dict[str, str]:
    known = {item.id for item in project.instances}
    overrides: dict[str, str] = {}
    for raw in raw_values:
        if "=" not in raw:
            raise ValueError(f"健康状态变更 {raw!r} 必须形如 INSTANCE=up|down")
        instance_id, status = raw.split("=", 1)
        instance_id = instance_id.strip()
        status = status.strip().lower()
        if not instance_id or instance_id not in known:
            raise ValueError(f"健康状态变更是未知实例: {instance_id!r}")
        if status not in ("up", "down"):
            raise ValueError(f"实例 {instance_id!r} 的健康状态必须是 up 或 down")
        overrides[instance_id] = status
    return overrides


def _changed_config(base: PoolConfig, args: argparse.Namespace) -> PoolConfig:
    values: dict[str, Any] = {}
    if args.change_max_idle_connections is not None:
        values["max_idle_connections"] = args.change_max_idle_connections
    if args.change_max_concurrent_per_connection is not None:
        values["max_concurrent_per_connection"] = (
            args.change_max_concurrent_per_connection
        )
    if args.change_idle_timeout_seconds is not None:
        values["idle_timeout_tick"] = seconds_to_ticks(
            args.change_idle_timeout_seconds
        )
    if args.change_verify_deadline_seconds is not None:
        values["verify_deadline_tick"] = seconds_to_ticks(
            args.change_verify_deadline_seconds
        )
    if args.change_reroute_penalty_seconds is not None:
        values["reroute_penalty_tick"] = seconds_to_ticks(
            args.change_reroute_penalty_seconds
        )
    return replace(base, **values)


def _auto_changed_config(base: PoolConfig) -> PoolConfig:
    if base.idle_timeout_tick < 1_000_000:
        changed_timeout = base.idle_timeout_tick + 500_000
    else:
        changed_timeout = max(250_000, base.idle_timeout_tick // 2)
    return replace(base, idle_timeout_tick=changed_timeout)


def _change_description(
    *,
    base: PoolConfig,
    changed: PoolConfig,
    change_at: float | None,
    auto_generated: bool,
    health_overrides: dict[str, str],
    applied: bool,
) -> dict[str, Any]:
    base_values = base.as_dict()
    changed_values = changed.as_dict()
    parameter_changes: dict[str, Any] = {}
    for key in base_values:
        if base_values[key] != changed_values[key]:
            parameter_changes[key] = {
                "from": base_values[key],
                "to": changed_values[key],
            }
    return {
        "applied": applied,
        "auto_generated": auto_generated,
        "at_seconds": change_at,
        "parameter_changes": parameter_changes,
        "instance_health_changes": dict(sorted(health_overrides.items())),
        "recompute_policy": (
            "preserve terminal requests before change_at; recompute the rest and "
            "compare every request with an independent full replay"
        ),
    }


def _emit(report: dict[str, Any], args: argparse.Namespace) -> None:
    text = json.dumps(
        report,
        ensure_ascii=False,
        sort_keys=True,
        indent=None if args.compact else 2,
        separators=(",", ":") if args.compact else None,
    )
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    sys.stdout.write(text + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        project_data, source, seed = _load_project_data(args)
    except ValueError as exc:
        parser.error(str(exc))

    load_result = load_project(project_data, source=source)
    if not load_result.valid:
        if isinstance(project_data, dict) and "_load_error" in project_data:
            load_result.errors.insert(
                0,
                {
                    "code": "PROJECT_FILE_ERROR",
                    "entry_id": "*",
                    "field_path": "$",
                    "message": str(project_data["_load_error"]),
                    "source": source,
                },
            )
        if args.dump_project is not None:
            args.dump_project.parent.mkdir(parents=True, exist_ok=True)
            args.dump_project.write_text(
                json.dumps(project_data, ensure_ascii=False, sort_keys=True, indent=2)
                + "\n",
                encoding="utf-8",
            )
        _emit(
            build_invalid_report(
                project_data=project_data,
                errors=load_result.errors,
                raw_requests=load_result.raw_requests,
                seed=seed,
            ),
            args,
        )
        return 2

    project = load_result.project
    assert project is not None
    try:
        health_overrides = _parse_health_overrides(
            args.change_instance_health,
            project,
        )
    except ValueError as exc:
        parser.error(str(exc))

    base_config = project.policy
    changed_config = _changed_config(base_config, args)
    explicit_change = (
        changed_config != base_config
        or bool(health_overrides)
        or args.change_at is not None
    )
    auto_generated = False

    if args.no_incremental:
        applied = False
        change_at: float | None = None
        changed_config = base_config
        health_overrides = {}
    elif explicit_change:
        applied = True
        change_at = 0.0 if args.change_at is None else args.change_at
        if changed_config == base_config and not health_overrides:
            changed_config = _auto_changed_config(base_config)
            auto_generated = True
    else:
        applied = True
        auto_generated = True
        max_arrival = max(
            (item.arrival_tick for item in project.requests),
            default=0,
        )
        change_at = round((max_arrival * 0.35) / 1_000_000, 6)
        changed_config = _auto_changed_config(base_config)

    change_tick = None if change_at is None else seconds_to_ticks(change_at)
    change_description = _change_description(
        base=base_config,
        changed=changed_config,
        change_at=change_at,
        auto_generated=auto_generated,
        health_overrides=health_overrides,
        applied=applied,
    )

    if args.dump_project is not None:
        args.dump_project.parent.mkdir(parents=True, exist_ok=True)
        args.dump_project.write_text(
            json.dumps(project_data, ensure_ascii=False, sort_keys=True, indent=2)
            + "\n",
            encoding="utf-8",
        )

    report = build_valid_report(
        project=project,
        project_data=project_data,
        baseline_config=base_config,
        changed_config=changed_config,
        change_tick=change_tick,
        health_overrides=health_overrides,
        change_description=change_description,
    )
    _emit(report, args)
    return 0

