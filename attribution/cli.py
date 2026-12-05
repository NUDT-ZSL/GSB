"""归因内核命令行入口。"""

import argparse
import json
import sys
from pathlib import Path

from .persistence import ReportStore
from .pipeline import diff_reports, load_report, persist_report, run_attribution

DEFAULT_STORE = Path("runs")


def _print(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _cmd_run(args: argparse.Namespace) -> int:
    report = run_attribution(
        events_path=args.events,
        quotas_path=args.quotas,
        specs_path=args.specs,
        batch_id=args.batch_id,
    )
    report_path = persist_report(report, args.store)
    payload = {
        "batch_id": args.batch_id,
        "report_path": str(report_path),
        "summary": report["summary"],
        "top_device_bottlenecks": report["bottleneck_ranking"]["by_device"][:3],
        "top_group_bottlenecks": report["bottleneck_ranking"]["by_group"][:3],
        "quota_violations": report["quota_violations"],
        "comm_hotspot_windows": report["comm_hotspot_windows"],
        "suggestions": report["suggestions"],
        "contradictions": report["contradictions"],
    }
    _print(payload)
    return 0


def _cmd_replay(args: argparse.Namespace) -> int:
    first = run_attribution(
        args.events, args.quotas, args.specs, args.batch_id
    )
    second = run_attribution(
        args.events, args.quotas, args.specs, args.batch_id
    )
    result = diff_reports(first, second)
    step_checks = [
        {
            "step_id": item["step_id"],
            "group_id": item["group_id"],
            "device_id": item["device_id"],
            "sum_check_ok": item["sum_check_ok"],
            "difference": round(
                item["compute_sec"]
                + item["comm_sec"]
                + item["idle_sec"]
                - item["total_sec"],
                6,
            ),
        }
        for item in first["device_step_breakdowns"]
    ]
    if args.save:
        path = persist_report(first, args.store)
        result["saved_report_path"] = str(path)
    result["per_step_sum_checks"] = step_checks
    _print(result)
    return 0 if result["identical"] else 1


def _cmd_fetch(args: argparse.Namespace) -> int:
    report = load_report(args.batch_id, args.store)
    if args.section:
        payload = {
            "batch_id": args.batch_id,
            args.section: report[args.section],
        }
    else:
        payload = report
    _print(payload)
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    store = ReportStore(args.store)
    _print({"store": str(store.history_dir), "batches": store.list_batches()})
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    first = load_report(args.batch_a, args.store)
    second = load_report(args.batch_b, args.store)
    _print(diff_reports(first, second))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="attribution",
        description="训练步计算/通信/空等瓶颈归因内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="执行一次归因并持久化")
    run_parser.add_argument("--events", required=True)
    run_parser.add_argument("--quotas", required=True)
    run_parser.add_argument("--specs", required=True, dest="specs")
    run_parser.add_argument("--batch-id", required=True)
    run_parser.add_argument("--store", default=DEFAULT_STORE)
    run_parser.set_defaults(func=_cmd_run)

    replay_parser = subparsers.add_parser(
        "replay", help="同一输入连跑两次并逐训练步复算比对"
    )
    replay_parser.add_argument("--events", required=True)
    replay_parser.add_argument("--quotas", required=True)
    replay_parser.add_argument("--specs", required=True, dest="specs")
    replay_parser.add_argument("--batch-id", required=True)
    replay_parser.add_argument("--store", default=DEFAULT_STORE)
    replay_parser.add_argument(
        "--save", action="store_true", help="同时把首次结果持久化"
    )
    replay_parser.set_defaults(func=_cmd_replay)

    fetch_parser = subparsers.add_parser(
        "fetch", help="按训练批次回查历史归因结果"
    )
    fetch_parser.add_argument("--batch-id", required=True)
    fetch_parser.add_argument("--store", default=DEFAULT_STORE)
    fetch_parser.add_argument(
        "--section",
        choices=(
            "summary",
            "step_windows",
            "device_step_breakdowns",
            "device_step_flags",
            "bottleneck_ranking",
            "quota_violations",
            "comm_hotspot_windows",
            "suggestions",
            "contradictions",
        ),
    )
    fetch_parser.set_defaults(func=_cmd_fetch)

    history_parser = subparsers.add_parser(
        "history", help="列出已持久化的批次索引"
    )
    history_parser.add_argument("--store", default=DEFAULT_STORE)
    history_parser.set_defaults(func=_cmd_history)

    compare_parser = subparsers.add_parser(
        "compare", help="比对两个历史批次的归因差异"
    )
    compare_parser.add_argument("--batch-a", required=True)
    compare_parser.add_argument("--batch-b", required=True)
    compare_parser.add_argument("--store", default=DEFAULT_STORE)
    compare_parser.set_defaults(func=_cmd_compare)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
