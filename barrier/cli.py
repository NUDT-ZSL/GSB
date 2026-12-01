from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Sequence

from .db import LedgerDB
from .engine import BarrierEngine, StateError
from .input import InputError, load_config, load_events


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repair-material-barrier",
        description="按逻辑时刻重放维修资料分发屏障事件并持久化逐代次账目",
    )
    parser.add_argument(
        "--input",
        "-i",
        default="samples/input.json",
        help="固定种子输入配置 JSON（默认 samples/input.json）",
    )
    parser.add_argument(
        "--events",
        "-e",
        default="samples/events.jsonl",
        help="事件流 JSONL 或 JSON 数组（默认 samples/events.jsonl）",
    )
    parser.add_argument(
        "--db",
        "-d",
        default="barrier_ledger.sqlite3",
        help="SQLite 账目路径（默认 barrier_ledger.sqlite3）",
    )
    parser.add_argument(
        "--report",
        "-r",
        help="将完整逐帧报告写入指定 JSON 文件",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="向标准输出打印完整 JSON 报告",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="不打印逐帧文本，仅打印最终摘要",
    )
    parser.add_argument(
        "--max-events",
        "--stop-after",
        dest="max_events",
        type=int,
        default=None,
        metavar="N",
        help="本次最多再处理 N 条事件，用于演示中断后续算",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="删除现有 SQLite 账目后从头重放",
    )
    return parser


def _reset_database(path: Path) -> None:
    for candidate in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass


def _write_report(path: str, report: dict[str, Any]) -> None:
    report_path = Path(path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _format_list(values: Sequence[Any]) -> str:
    if not values:
        return "-"
    return ",".join(str(value) for value in values)


def _print_frame(frame: dict[str, Any]) -> None:
    event_id = frame.get("event_id") or "-"
    event_index = frame.get("event_index")
    seq_text = f"#{event_index}" if event_index is not None else "auto"
    print(
        f"[帧 {frame['frame_no']:03d}] t={frame['logical_time']} "
        f"event={event_id}({seq_text}) "
        f"gen={frame.get('generation_id') or '-'} "
        f"state={frame.get('state')} decision={frame['decision']}"
    )
    print(
        f"  参与={_format_list(frame.get('participants', []))} "
        f"到达={_format_list(frame.get('arrived', []))} "
        f"落后={_format_list(frame.get('laggards', []))}"
    )
    membership = frame.get("membership", {})
    added = membership.get("added", [])
    removed = membership.get("removed", [])
    if added or removed:
        print(f"  集合变化=新增[{_format_list(added)}] 移除[{_format_list(removed)}]")
    if frame.get("ignored_ack_event_ids"):
        print(f"  忽略重复/无效回执={_format_list(frame['ignored_ack_event_ids'])}")
    if frame.get("dispatch_plan"):
        task_text = ",".join(
            f"{task['terminal_id']}->阶段{task['stage_no']}"
            for task in frame["dispatch_plan"]
        )
        print(f"  下发计划={task_text}")
    print(f"  依据={frame['detail']}")


def _print_summary(report: dict[str, Any], processed_now: int) -> None:
    summary = report["summary"]
    print("")
    print(
        f"本次处理事件={processed_now} "
        f"事件进度={summary['processed_event_count']}/{summary['total_event_count']} "
        f"代次={summary['generation_count']} "
        f"下发任务={summary['dispatch_task_count']} "
        f"未补确认={summary['unresolved_late_confirmation_count']}"
    )
    if summary["complete"]:
        print("状态=已完成")
    else:
        print(
            "状态=未完成，可使用相同参数再次运行以从 SQLite 游标续算"
            + (
                f"；当前代次={summary['current_generation_id']}"
                if summary["current_generation_id"]
                else ""
            )
        )


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    db_path = Path(args.db)
    if args.reset:
        _reset_database(db_path)
    if args.max_events is not None and args.max_events < 0:
        print("--max-events 不能为负数", file=sys.stderr)
        return 2

    database: LedgerDB | None = None
    try:
        config = load_config(args.input)
        events = load_events(args.events, config)
        database = LedgerDB(db_path)
        engine = BarrierEngine(config=config, events=events, db=database)
        processed_now = engine.run(max_events=args.max_events)
        report = engine.build_report()
        if args.report:
            _write_report(args.report, report)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            if not args.quiet:
                for frame in report["frames"]:
                    _print_frame(frame)
            _print_summary(report, processed_now)
            print(f"SQLite 账目={db_path}")
            if args.report:
                print(f"完整报告={args.report}")
        return 0
    except (InputError, StateError, sqlite3.Error, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    finally:
        if database is not None:
            database.close()
