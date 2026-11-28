from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from order_index.builder import SimulatedCrash
from order_index.pipeline import OnlineIndexPipeline
from order_index.sample import runtime_paths


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build and validate online SQLite indexes under concurrent writes."
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="demo",
        choices=("demo", "resume", "prepare"),
        help="demo resets and runs; resume continues a checkpointed build; prepare only seeds data",
    )
    parser.add_argument(
        "--workdir",
        default="runtime",
        help="runtime directory containing orders.db, events.json and report.json",
    )
    parser.add_argument(
        "--definitions",
        default="config/index_definitions.json",
        help="index/query definition JSON",
    )
    parser.add_argument(
        "--simulate-crash",
        choices=("scan", "replay"),
        help="exit with status 75 after a persisted checkpoint",
    )
    parser.add_argument(
        "--crash-after",
        type=int,
        default=2,
        help="number of scan chunks or replay batches to commit before the simulated crash",
    )
    parser.add_argument(
        "--no-reset",
        action="store_true",
        help="with demo, continue an existing runtime instead of rebuilding it",
    )
    parser.add_argument(
        "--print-json",
        action="store_true",
        help="also print the complete JSON report to stdout",
    )
    return parser


def _arguments_for_crash(stage: str, after: int) -> dict[str, int | None]:
    return {
        "crash_after_scan_chunks": after if stage == "scan" else None,
        "crash_after_replay_batches": after if stage == "replay" else None,
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    workdir = Path(args.workdir)
    definitions = Path(args.definitions)
    if not definitions.exists():
        print(f"索引定义不存在: {definitions}", file=sys.stderr)
        return 2

    crash = _arguments_for_crash(args.simulate_crash, args.crash_after) if args.simulate_crash else {}
    pipeline = OnlineIndexPipeline(workdir, definitions, **crash)

    if args.command == "resume":
        if not runtime_paths(workdir)["db"].exists():
            print(
                f"没有可恢复的数据库: {runtime_paths(workdir)['db']}；请先运行 demo",
                file=sys.stderr,
            )
            return 2
        pipeline.ensure_prepared()
    elif args.command == "prepare":
        pipeline.prepare()
        print(f"样本已生成: {runtime_paths(workdir)['db']}")
        print(f"事件流已生成: {runtime_paths(workdir)['events']}")
        return 0
    else:
        if not args.no_reset:
            pipeline.prepare()
        else:
            pipeline.ensure_prepared()

    try:
        report = pipeline.run()
    except SimulatedCrash as exc:
        payload = {
            "simulated_crash": exc.stage,
            "checkpoint_persisted": True,
            "checkpoint": exc.detail,
            "resume_command": (
                f"python3 main.py resume --workdir {workdir} "
                f"--definitions {definitions}"
            ),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return 75

    paths = runtime_paths(workdir)
    print(pipeline.render_human_report(report))
    print(f"JSON 报告: {paths['report']}")
    print(f"文本报告: {paths['human_report']}")
    if args.print_json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["final_checks"]["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
