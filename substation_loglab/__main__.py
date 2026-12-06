"""命令行入口：demo 全流程、SQLite 回看、内置自检。"""

import argparse
import json
import sys

from . import pipeline
from .storage import query_event, query_sequence


def _print(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m substation_loglab",
        description="本机离线的变电站异构日志模板归并与异常序列定位组件",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser("demo", help="生成样本并运行完整分析流程")
    demo.add_argument("--seed", type=int, default=42, help="固定随机种子")
    demo.add_argument("--count", type=int, default=300, help="样本总行数（含坏行）")
    demo.add_argument("--burst-count", type=int, default=None,
                      help="注入异常事件条数，默认按 count 推导")
    demo.add_argument("--out", default="demo_data", help="产物输出目录")

    seq = sub.add_parser("query-sequence", help="按序列编号回看定位依据")
    seq.add_argument("--db", required=True)
    seq.add_argument("--id", required=True, dest="sequence_id")

    evt = sub.add_parser("query-event", help="按事件编号回看模板与所属序列")
    evt.add_argument("--db", required=True)
    evt.add_argument("--id", required=True, dest="event_id")

    check = sub.add_parser("self-check", help="用已知注入答案核对覆盖与误报")
    check.add_argument("--seed", type=int, default=42)
    check.add_argument("--count", type=int, default=300)
    check.add_argument("--burst-count", type=int, default=None)
    check.add_argument("--out", default="demo_data/selfcheck")

    args = parser.parse_args(argv)

    if args.command == "demo":
        result = pipeline.run(args.seed, args.count, args.out,
                              burst_count=args.burst_count)
        print("分析完成，产物目录：%s" % args.out)
        for key in ("log", "manifest", "templates", "stats", "bursts",
                    "sequences", "errors", "report", "db"):
            print(f"  - {key}: {result['paths'][key]}")
        print("摘要：%s" % json.dumps(result["meta"], ensure_ascii=False,
                                      sort_keys=True))
        return 0

    if args.command == "query-sequence":
        payload = query_sequence(args.db, args.sequence_id)
        if payload is None:
            print("未找到序列：%s" % args.sequence_id, file=sys.stderr)
            return 2
        _print(payload)
        return 0

    if args.command == "query-event":
        payload = query_event(args.db, args.event_id)
        if payload is None:
            print("未找到事件：%s" % args.event_id, file=sys.stderr)
            return 2
        _print(payload)
        return 0

    if args.command == "self-check":
        from .selfcheck import run_self_check
        outcome = run_self_check(args.seed, args.count, args.out,
                                 burst_count=args.burst_count)
        _print(outcome)
        return 0 if outcome["passed"] else 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
