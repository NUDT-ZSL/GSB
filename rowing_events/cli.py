from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .demo import generate_demo
from .pipeline import run_pipeline
from .resources import peak_rss_mib
from .store import query_athlete_day


def _print_json(obj: object) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _run(args: argparse.Namespace) -> int:
    summary = run_pipeline(
        args.input_dir,
        args.output_dir,
        records_paths=args.records or (),
        annotation_paths=args.annotations or (),
        roster_paths=args.roster or (),
        position_paths=args.positions or (),
    )
    passed = bool(summary["validation"].get("all_required_checks_passed"))
    if args.quiet:
        print(
            f"records={summary['records']} events={summary['events']} "
            f"chains={summary['chains']} unbound={summary['unbound']} "
            f"elapsed={summary['performance']['elapsed_seconds']:.3f}s "
            f"rss={summary['performance']['peak_rss_mib']:.1f}MiB "
            f"passed={passed}"
        )
    else:
        _print_json(summary)
    return 0 if passed else 2


def _query(args: argparse.Namespace) -> int:
    result = query_athlete_day(args.db, args.athlete, args.date)
    if args.format == "text":
        print(f"状态: {result['status']}")
        print(result.get("message", ""))
        for row in result.get("rows", []):
            print(f"\n{row['athlete_name']} ({row['athlete_id']}) {row['date']}")
            print(
                f"  记录 {row['record_count']} 条，已绑定 {row['bound_count']}，"
                f"待补录 {row['pending_count']}"
            )
            for window in row.get("windows", []):
                print(f"  [{window['time_window'] or '时间未定'}] {window['status']}")
                for action in window.get("actions", []):
                    print(
                        f"    - {action['action_type']} / 桨频 {action['rate_level'] or '缺失'}"
                        f" / 船速 {action.get('speed_label') or '无响应'}"
                    )
                    print(f"      出处 {action['record_id']}: {action['source_text']}")
            for pending in row.get("pending_events", []):
                print(
                    f"  待补录 {pending['event_id']} 缺 {','.join(pending.get('missing_arguments') or [])}"
                    f" 出处 {pending['record_id']}: {pending['source_text']}"
                )
    else:
        _print_json(result)
    return 0


def _validate(args: argparse.Namespace) -> int:
    summary_path = Path(args.out) / "summary.json"
    validation_path = Path(args.out) / "validation.json"
    if args.summary:
        summary_path = Path(args.summary)
    if args.validation:
        validation_path = Path(args.validation)
    if summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        validation = summary.get("validation", {})
    elif validation_path.exists():
        validation = json.loads(validation_path.read_text(encoding="utf-8"))
        summary = {}
    else:
        print(f"找不到 {summary_path} 或 {validation_path}", file=sys.stderr)
        return 2
    _print_json({"summary": summary.get("performance", {}), "validation": validation})
    return 0 if validation.get("all_required_checks_passed") else 2


def _generate(args: argparse.Namespace) -> int:
    summary = generate_demo(
        args.output_dir,
        record_count=args.records,
        athlete_count=args.athletes,
        seed=args.seed,
        sequences=args.sequences,
    )
    _print_json(summary)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rowing-events",
        description="离线赛艇训练动作事件抽取、论元绑定、关系链与 SQLite 回查。",
    )
    parser.add_argument("--version", action="version", version="1.0.0")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="整批处理训练记录")
    run.add_argument("input_dir", nargs="?", default=os.environ.get("ROWING_INPUT_DIR", "data"))
    run.add_argument("--input-dir", dest="input_dir_opt")
    run.add_argument("--output-dir", "--out", dest="output_dir", default=os.environ.get("ROWING_OUTPUT_DIR", "outputs"))
    run.add_argument("--records", nargs="+")
    run.add_argument("--annotations", "--labels", nargs="+")
    run.add_argument("--roster", nargs="+")
    run.add_argument("--positions", "--seat-map", nargs="+")
    run.add_argument("--quiet", action="store_true")

    query = sub.add_parser("query", help="按队员与日期回看关系链")
    query.add_argument("--db", default="outputs/rowing_events.sqlite3")
    query.add_argument("--athlete", "--member", required=True)
    query.add_argument("--date", required=True)
    query.add_argument("--format", choices=("json", "text"), default="text")

    validate = sub.add_parser("validate", help="读取批处理验收结果")
    validate.add_argument("--out", default="outputs")
    validate.add_argument("--summary")
    validate.add_argument("--validation")

    generate = sub.add_parser("generate", help="生成可复现验收数据")
    generate.add_argument("--out", "--output-dir", dest="output_dir", default="artifacts/demo")
    generate.add_argument("--records", type=int, default=1500)
    generate.add_argument("--athletes", type=int, default=16)
    generate.add_argument("--sequences", type=int, default=20)
    generate.add_argument("--seed", type=int, default=20261212)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    if not argv:
        if Path("data").exists():
            argv = ["run", "data", "--out", "outputs"]
        elif Path("manifest.json").exists() or any(Path(".").glob("records*.jsonl")) or any(Path(".").glob("*记录*.jsonl")):
            argv = ["run", ".", "--out", "outputs"]
        else:
            parser.print_help()
            return 0
    # 允许 `main.py 某个目录` 直接作为 run 的简写。
    if argv and argv[0] not in {"run", "query", "validate", "generate"} and not argv[0].startswith("-"):
        argv = ["run", *argv]
    args = parser.parse_args(argv)
    if args.command == "run":
        if getattr(args, "input_dir_opt", None):
            args.input_dir = args.input_dir_opt
        return _run(args)
    if args.command == "query":
        return _query(args)
    if args.command == "validate":
        return _validate(args)
    if args.command == "generate":
        return _generate(args)
    parser.print_help()
    return 0
