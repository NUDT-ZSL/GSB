"""命令行入口：``python run.py [--seed S] [--out DIR]`` 与 ``query`` 子命令。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import DEFAULT_SEED
from .acceptance import run_pipeline
from .storage import Store

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "outputs"
DEFAULT_DB = DEFAULT_OUT / "lab_scheduler.db"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="共享实验仪器预约高峰准入调度系统（标准库、确定性、可自检）",
    )
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="生成确定性样本，运行归一/调度/参考核对/增量比对/持久化与验收")
    run_parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定整数种子（默认 %(default)s）")
    run_parser.add_argument("--out", default=str(DEFAULT_OUT), help="报告与数据库输出目录")
    run_parser.add_argument("--db", default=None, help="SQLite 路径（默认 <out>/lab_scheduler.db）")

    query_parser = sub.add_parser("query", help="按任务标识与逻辑时刻回查裁决依据")
    query_parser.add_argument("--task", required=True, help="任务标识，例如 T-A03")
    query_parser.add_argument("--at", type=int, default=None, help="逻辑时刻（返回该时刻及之前最近裁决）")
    query_parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 数据库路径")
    query_parser.add_argument("--run-id", default="main", help="运行标识（默认 main）")
    query_parser.add_argument("--json", action="store_true", help="以 JSON 输出")
    return parser


def _cmd_run(args: argparse.Namespace) -> int:
    result = run_pipeline(seed=args.seed, out_dir=args.out, db_path=args.db)
    print("=" * 78)
    print(f"实验室仪器准入调度流水线完成  seed={result['seed']}")
    print(f"输出目录: {result['out_dir']}")
    print(f"数据库:   {result['db_path']}")
    print("-" * 78)
    for check in result["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['name']}")
        if check["detail"]:
            print(f"       {check['detail']}")
    print("-" * 78)
    inc = result["incremental_outcomes"]
    ok_inc = sum(1 for o in inc if o["suffix_equality"]["matched"]
                 and o["closure_completeness"]["matched"] and o["merged_ledger"]["matched"])
    print(f"增量重算场景 {ok_inc}/{len(inc)} 与全量重算一致；"
          f"参考排队器核对 {'一致' if result['comparison']['matched'] else '存在差异'}")
    print(f"总体结论: {'全部验收通过 ✅' if result['all_passed'] else '存在未通过项 ❌'}")
    print("主要报告:")
    for key in ("验收总报告 acceptance_report.md", "参考报告 reference_report.md",
                "增量报告 incremental_report.md", "调度报告 schedule_report.md",
                "配额报告 quota_report.md", "归一报告 normalization_report.md"):
        if key in result["artifacts"]:
            print(f"  - {result['artifacts'][key]}")
    print("回查示例: python run.py query --task T-A03 --at 60")
    return 0 if result["all_passed"] else 1


def _cmd_query(args: argparse.Namespace) -> int:
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"数据库不存在: {db_path}；请先运行 python run.py", file=sys.stderr)
        return 2
    store = Store(str(db_path))
    try:
        rows = store.query_decisions(args.task, run_id=args.run_id, at_time=args.at)
        if not rows:
            print(f"未找到任务 {args.task}（run_id={args.run_id}, at={args.at}）的裁决记录")
            return 0
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
            return 0
        print(f"任务 {args.task} 的裁决依据（run_id={args.run_id}"
              + (f"，time<={args.at}" if args.at is not None else "，全部时刻") + "）：")
        for row in rows:
            print(f"  t={row['time']:>4} cp#{row['checkpoint_index']} "
                  f"{row['decision']:<6} rank={row['rank_no']} pos={row['queue_position']} "
                  f"inst={row['instrument_id'] or '-'} waited={row['waited']} "
                  f"key={row['rank_key_json']}")
            print(f"        依据: {row['reason']}")
        ledger = store.query_ledger(args.task, run_id=args.run_id)
        if ledger:
            print("  配额账本:")
            for entry in ledger:
                print(f"    #{entry['seq']} t={entry['time']} {entry['kind']:<8} "
                      f"amount={entry['amount_min']} du={entry['delta_used']} dh={entry['delta_held']} "
                      f"{entry['reason']}")
        return 0
    finally:
        store.close()


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw or raw[0] not in ("run", "query", "-h", "--help"):
        raw = ["run"] + raw
    args = build_parser().parse_args(raw)
    if args.command == "query":
        return _cmd_query(args)
    return _cmd_run(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
