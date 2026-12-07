"""命令行入口：生成样本、执行审计、批次回读与重放比对。"""

from __future__ import annotations

import argparse
import json
import sys

from .persistence import canonical_json, load_run, replay_compare, save_run
from .pipeline import analyze_recording


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rhythm-audit", description="离线朗读节奏时序偏差审计")
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze = subparsers.add_parser("analyze", help="对单条录音执行审计并持久化")
    analyze.add_argument("--wav", required=True)
    analyze.add_argument("--annotation", required=True)
    analyze.add_argument("--config", required=True)
    analyze.add_argument("--student", required=True)
    analyze.add_argument("--batch", required=True)
    analyze.add_argument("--recording-id", required=True)
    analyze.add_argument("--run-id", required=True)
    analyze.add_argument("--store", default="data/store")

    replay = subparsers.add_parser("replay", help="按批次回读两次运行并逐字段比对")
    replay.add_argument("--store", default="data/store")
    replay.add_argument("--student", required=True)
    replay.add_argument("--batch", required=True)
    replay.add_argument("--previous-run", required=True)
    replay.add_argument("--current-run", required=True)

    generate = subparsers.add_parser("generate", help="生成本地合成练习样本")
    generate.add_argument("--script", default="scripts/generate_samples.py")

    args = parser.parse_args(argv)
    if args.command == "generate":
        import runpy

        runpy.run_path(args.script, run_name="__main__")
        return 0

    if args.command == "analyze":
        result = analyze_recording(
            args.wav,
            args.annotation,
            args.config,
            args.student,
            args.batch,
            args.recording_id,
            args.run_id,
        )
        path = save_run(args.store, result)
        print(json.dumps({"saved": str(path), "status": result["status"]}, ensure_ascii=False, indent=2))
        return 0

    previous = load_run(args.store, args.student, args.batch, args.previous_run)
    current = load_run(args.store, args.student, args.batch, args.current_run)
    comparison = replay_compare(previous, current)
    print(canonical_json(comparison))
    return 0 if comparison["identical"] else 1


if __name__ == "__main__":
    sys.exit(main())

