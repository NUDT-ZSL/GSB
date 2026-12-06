"""Command-line entry point for planning, querying, comparison, and verification."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import ConfigError, SchedulerConfig, build_config
from .generator import generate_events, inject_bad_samples
from .reference import verify_result_dict
from .scheduler import Scheduler, run_with_comparison
from .storage import SQLiteStore


DEFAULT_DB = "artifacts/speech_batch.sqlite"


def _emit(payload: Any, output: str | None, pretty: bool = True) -> None:
    text = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2 if pretty else None,
        separators=None if pretty else (",", ":"),
    )
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(text + "\n", encoding="utf-8")
    print(text)


def _read_events(path: str) -> list[Any]:
    if path == "-":
        payload = json.load(sys.stdin)
    else:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(payload, dict) and "events" in payload:
        payload = payload["events"]
    if not isinstance(payload, list):
        raise ValueError("事件文件必须是 JSON 数组，或包含 events 数组的对象")
    return payload


def _config_from_args(args: argparse.Namespace) -> SchedulerConfig:
    values: dict[str, Any] = {
        "window_length": 10,
        "capacity": 4,
        "cost_unit_price": 1.0,
        "cost_limit": 40,
        "cost_tolerance": "0.000001",
        "drain_windows": 2,
        "max_split_children": 2,
    }
    if args.config:
        file_values = json.loads(Path(args.config).read_text(encoding="utf-8"))
        if not isinstance(file_values, dict):
            raise ValueError("配置文件必须是 JSON 对象")
        unknown = set(file_values) - set(values)
        if unknown:
            raise ValueError(f"配置文件包含未知字段：{', '.join(sorted(unknown))}")
        values.update(file_values)
    for field in values:
        override = getattr(args, field, None)
        if override is not None:
            values[field] = override
    return build_config(values)


def _configure_run_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=2026, help="固定种子")
    parser.add_argument("--count", type=int, default=48, help="生成事件数")
    parser.add_argument("--window-length", help="批窗长度（逻辑时间单位，默认 10）")
    parser.add_argument("--capacity", help="单批最大成员数（默认 4）")
    parser.add_argument("--cost-unit-price", help="填充时长单价（默认 1.0）")
    parser.add_argument("--cost-limit", help="单批成本上限（默认 40）")
    parser.add_argument("--cost-tolerance", help="守恒校验容差（默认 0.000001）")
    parser.add_argument("--drain-windows", help="末条到达后的排空窗口数（默认 2）")
    parser.add_argument(
        "--max-split-children",
        help="单个超成本候选最多直接拆出的子批数（默认 2）",
    )
    parser.add_argument("--config", help="JSON 配置文件；命令行参数优先")
    parser.add_argument("--events-file", help="外部 JSON 事件流；缺省使用固定种子生成器")
    parser.add_argument(
        "--inject-bad-samples",
        action="store_true",
        help="注入负时长、负到达时刻和超出理论成本上限的坏样本",
    )
    parser.add_argument("--db", default=DEFAULT_DB, help="SQLite 数据库路径")
    parser.add_argument("--output", help="将完整 JSON 结果另存到文件")
    parser.add_argument("--write-events", help="将本次输入事件另存到 JSON 文件")
    parser.add_argument("--compact", action="store_true", help="输出紧凑 JSON")


def _run_command(args: argparse.Namespace) -> int:
    try:
        config = _config_from_args(args)
    except ConfigError as exc:
        _emit(exc.to_dict(), None, not args.compact)
        return 2
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        _emit(
            {
                "status": "ERROR",
                "stage": "config",
                "error_code": "E_CONFIG_FILE_INVALID",
                "message": str(exc),
                "path": args.config,
            },
            None,
            not args.compact,
        )
        return 2

    if args.events_file:
        try:
            events = _read_events(args.events_file)
        except Exception as exc:
            _emit(
                {
                    "status": "ERROR",
                    "stage": "input",
                    "error_code": "E_EVENTS_FILE_INVALID",
                    "message": str(exc),
                    "path": args.events_file,
                },
                None,
                not args.compact,
            )
            return 2
    else:
        if args.count < 0:
            _emit(
                {
                    "status": "ERROR",
                    "stage": "input",
                    "error_code": "E_EVENT_COUNT_NEGATIVE",
                    "message": "事件数量不能为负值",
                },
                None,
                not args.compact,
            )
            return 2
        width = int(config.window_length) if config.window_length == int(config.window_length) else 10
        events = generate_events(seed=args.seed, count=args.count, window_length=width)

    if args.inject_bad_samples:
        events = inject_bad_samples(events, config)

    if args.write_events:
        Path(args.write_events).parent.mkdir(parents=True, exist_ok=True)
        Path(args.write_events).write_text(
            json.dumps(events, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    scheduler = Scheduler(config)
    result = scheduler.run(events, seed=args.seed)
    store = SQLiteStore(args.db)
    store.save_run(result)
    payload = result.to_dict()
    payload["database"] = {"path": str(Path(args.db).resolve()), "run_id": result.run_id}
    _emit(payload, args.output, not args.compact)
    return 0


def _query_command(args: argparse.Namespace) -> int:
    if not Path(args.db).exists():
        _emit(
            {
                "status": "ERROR",
                "error_code": "E_DATABASE_NOT_FOUND",
                "message": f"数据库不存在：{args.db}",
            },
            None,
            not args.compact,
        )
        return 2
    store = SQLiteStore(args.db)
    try:
        if args.job_id:
            payload = store.query_job(args.job_id, run_id=args.run_id)
        else:
            payload = store.query_window(args.window, run_id=args.run_id)
    except KeyError as exc:
        _emit(
            {
                "status": "ERROR",
                "error_code": "E_RUN_NOT_FOUND",
                "message": str(exc),
            },
            None,
            not args.compact,
        )
        return 2
    payload["status"] = "OK" if payload.get("found") else "NOT_FOUND"
    _emit(payload, args.output, not args.compact)
    return 0


def _compare_command(args: argparse.Namespace) -> int:
    if not Path(args.db).exists():
        _emit(
            {
                "status": "ERROR",
                "error_code": "E_DATABASE_NOT_FOUND",
                "message": f"数据库不存在：{args.db}",
            },
            None,
            not args.compact,
        )
        return 2
    store = SQLiteStore(args.db)
    record = store.load_run(args.run_id)
    if record is None:
        _emit(
            {
                "status": "ERROR",
                "error_code": "E_RUN_NOT_FOUND",
                "message": "未找到可对照的运行记录",
            },
            None,
            not args.compact,
        )
        return 2

    try:
        old_config = build_config(record["config"])
        overrides: dict[str, Any] = {}
        if args.window_length is not None:
            overrides["window_length"] = args.window_length
        if args.capacity is not None:
            overrides["capacity"] = args.capacity
        if args.cost_unit_price is not None:
            overrides["cost_unit_price"] = args.cost_unit_price
        if args.cost_limit is not None:
            overrides["cost_limit"] = args.cost_limit
        if args.cost_tolerance is not None:
            overrides["cost_tolerance"] = args.cost_tolerance
        if args.drain_windows is not None:
            overrides["drain_windows"] = args.drain_windows
        if args.max_split_children is not None:
            overrides["max_split_children"] = args.max_split_children
        new_config = old_config.with_overrides(**overrides) if overrides else old_config
    except ConfigError as exc:
        _emit(exc.to_dict(), None, not args.compact)
        return 2

    old_result = Scheduler(old_config).run(record["events"], seed=record["seed"])
    local_result = run_with_comparison(
        Scheduler(new_config), record["events"], record["seed"], old_result
    )
    store.save_run(local_result)
    payload = {
        "status": local_result.comparison["status"],
        "old_run_id": old_result.run_id,
        "new_run_id": local_result.run_id,
        "old_config": old_config.to_dict(),
        "new_config": new_config.to_dict(),
        "comparison": local_result.comparison,
        "local_summary": local_result.summary,
        "local_recompute": local_result.recompute,
        "database": {"path": str(Path(args.db).resolve()), "run_id": local_result.run_id},
    }
    _emit(payload, args.output, not args.compact)
    return 0


def _verify_command(args: argparse.Namespace) -> int:
    if not Path(args.db).exists():
        _emit(
            {
                "status": "ERROR",
                "error_code": "E_DATABASE_NOT_FOUND",
                "message": f"数据库不存在：{args.db}",
            },
            None,
            not args.compact,
        )
        return 2
    store = SQLiteStore(args.db)
    result = store.load_result(args.run_id)
    if result is None:
        _emit(
            {
                "status": "ERROR",
                "error_code": "E_RUN_NOT_FOUND",
                "message": "未找到可校验的运行记录",
            },
            None,
            not args.compact,
        )
        return 2
    report = verify_result_dict(result)
    report["run_id"] = result.get("run_id")
    _emit(report, args.output, not args.compact)
    return 0 if report["status"] == "PASS" else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="speech_batch",
        description="固定批窗下的录音作业合批、成本核算与 SQLite 回查内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="生成/读取事件流并执行合批核算")
    _configure_run_parser(run_parser)
    run_parser.set_defaults(handler=_run_command)

    query_parser = subparsers.add_parser("query", help="按提交标识或批窗编号回查")
    query_parser.add_argument("--db", default=DEFAULT_DB)
    query_parser.add_argument("--run-id")
    exclusive = query_parser.add_mutually_exclusive_group(required=True)
    exclusive.add_argument("--job-id")
    exclusive.add_argument("--window", type=int)
    query_parser.add_argument("--output")
    query_parser.add_argument("--compact", action="store_true")
    query_parser.set_defaults(handler=_query_command)

    compare_parser = subparsers.add_parser(
        "compare", help="调整参数后执行局部重算并与全量重算逐批对照"
    )
    compare_parser.add_argument("--db", default=DEFAULT_DB)
    compare_parser.add_argument("--run-id")
    compare_parser.add_argument("--window-length")
    compare_parser.add_argument("--capacity")
    compare_parser.add_argument("--cost-unit-price")
    compare_parser.add_argument("--cost-limit")
    compare_parser.add_argument("--cost-tolerance")
    compare_parser.add_argument("--drain-windows")
    compare_parser.add_argument("--max-split-children")
    compare_parser.add_argument("--output")
    compare_parser.add_argument("--compact", action="store_true")
    compare_parser.set_defaults(handler=_compare_command)

    verify_parser = subparsers.add_parser(
        "verify", help="用独立参考核算器复核全部批次指标"
    )
    verify_parser.add_argument("--db", default=DEFAULT_DB)
    verify_parser.add_argument("--run-id")
    verify_parser.add_argument("--output")
    verify_parser.add_argument("--compact", action="store_true")
    verify_parser.set_defaults(handler=_verify_command)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))

