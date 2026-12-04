"""派出台主程序（命令行）。

子命令：

    run             在工作目录运行派出台（默认项目目录），逐逻辑时刻调度，
                    每轮持久化 ``dispatch_state.json`` 并写出 reports/。
    append-check    读取 ``append_events.json``，做“局部重算 vs 全量重算”
                    逐项一致性比对，写出 reports/append_compare.json。

重复运行约定：

    python3 dispatcher.py run --fresh          # 丢弃旧状态，从头全量运行
    python3 dispatcher.py run --stop-after-round 3   # 运行到第 3 轮后暂停落盘
    python3 dispatcher.py run                   # 从 dispatch_state.json 恢复继续
    python3 dispatcher.py append-check          # 追加事件一致性验证
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scheduler import run_append_comparison, run_workdir  # noqa: E402


PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))


def _print_summary(workdir: str, ledger: dict[str, Any]) -> None:
    identity = ledger["identity"]
    print(f"[dispatch] workdir={workdir}")
    print(f"[dispatch] status={ledger['status']} stop_reason={ledger['stop_reason']} "
          f"advanced_rounds={ledger['advanced_rounds']}")
    print(f"[dispatch] identity: round_sum==batch_sum={identity['round_sum_equals_dispatched_batch_sum']} "
          f"tenant_sum==round_sum={identity['tenant_used_sum_equals_round_dispatched_sum']} "
          f"total_dispatched_blocks={identity['total_dispatched_blocks']}")
    print("[dispatch] tenant ledger:")
    for instrument_id, entry in ledger["tenants"].items():
        flag = " LOW_REMAINING" if entry["low_remaining_guarantee"] else ""
        cap_flag = " CAP_EXCEEDED_REQ" if entry["over_cap_blocks"] else ""
        print(
            f"  - {instrument_id}: w={entry['normalized_weight']} "
            f"G={entry['guarantee_blocks']} C={entry['cap_blocks']} "
            f"used={entry['used_blocks']} usedG={entry['used_guarantee_blocks']} "
            f"remG={entry['remaining_guarantee_blocks']} remC={entry['remaining_cap_blocks']} "
            f"avgBatch={entry['avg_batch_blocks']} overCapReq={entry['over_cap_blocks']}"
            f"{flag}{cap_flag}"
        )
    reports_dir = os.path.join(workdir, "reports")
    print(f"[dispatch] reports written to {reports_dir}")
    print(f"[dispatch] state file: {os.path.join(workdir, 'dispatch_state.json')}")


def cmd_run(args: argparse.Namespace) -> int:
    workdir = os.path.abspath(args.workdir or PROJECT_DIR)
    if not os.path.isdir(workdir):
        print(f"[dispatch][error] workdir not found: {workdir}", file=sys.stderr)
        return 2
    scheduler, ledger = run_workdir(
        workdir,
        fresh=args.fresh,
        stop_after_round=args.stop_after_round,
        resume=args.resume,
        write_reports=True,
    )
    _print_summary(workdir, ledger)
    state_status = scheduler.state["status"]
    if args.stop_after_round is not None and state_status == "paused":
        print(f"[dispatch] paused after round {args.stop_after_round}; "
              f"re-run without --stop-after-round to resume from state.")
    return 0


def cmd_append_check(args: argparse.Namespace) -> int:
    workdir = os.path.abspath(args.workdir or PROJECT_DIR)
    if not os.path.exists(os.path.join(workdir, "append_events.json")):
        print(f"[append-check][error] append_events.json not found in {workdir}", file=sys.stderr)
        return 2
    report = run_append_comparison(workdir)
    print(json.dumps({
        "matched": report["matched"],
        "effective_round": report["effective_round"],
        "frozen_rounds": report["frozen_rounds"],
        "recomputed_rounds": report["recomputed_rounds"],
        "affected_instruments": report["affected_instruments"],
        "checks": report["checks"],
        "difference_count": len(report["differences"]),
    }, ensure_ascii=False, indent=2, sort_keys=True))
    if report["differences"]:
        for diff in report["differences"][:20]:
            print(f"  DIFF {diff}")
        return 1
    print("[append-check] PASS: incremental recomputation equals full recomputation item-by-item.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="光谱校准块读取派出台（标准库实现）")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="运行派出台并持久化状态/报告")
    run_parser.add_argument("--workdir", default=None, help="样本与状态所在目录（默认项目目录）")
    run_parser.add_argument("--fresh", action="store_true", help="删除已有状态后从头运行")
    run_parser.add_argument("--resume", action="store_true", help="显式从状态恢复并继续")
    run_parser.add_argument("--stop-after-round", type=int, default=None,
                            help="处理完指定逻辑轮次后暂停落盘（用于重启恢复验证）")
    run_parser.set_defaults(func=cmd_run)

    append_parser = sub.add_parser("append-check", help="追加事件局部/全量重算一致性比对")
    append_parser.add_argument("--workdir", default=None, help="含 append_events.json 的目录")
    append_parser.set_defaults(func=cmd_append_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0].startswith("-"):
        # 省略子命令时默认执行 run，便于直接 `python3 dispatcher.py --fresh`
        raw = ["run", *raw]
    parser = build_parser()
    args = parser.parse_args(raw)
    try:
        return int(args.func(args))
    except Exception as exc:  # 主程序顶层兜底，避免裸栈中断演示
        print(f"[dispatch][fatal] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 99


if __name__ == "__main__":
    raise SystemExit(main())
