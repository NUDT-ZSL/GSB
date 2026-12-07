from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .audit import audit_output
from .pipeline import generate_baseline, replay_candidates, run_incremental


def _print(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="glaze_lab",
        description="离线、确定性的釉面候选关键帧生成与保真报告流水线",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子基线")
    generate.add_argument("--work-dir", default="work")
    generate.add_argument("--output-dir", default="work/output")
    generate.add_argument("--seed", type=int, default=None)

    increment = subparsers.add_parser("incremental", help="局部条件增量重生成")
    increment.add_argument("--work-dir", default="work")
    increment.add_argument("--base-output", default="work/output")
    increment.add_argument("--output-dir", default="work/output_incremental")
    increment.add_argument(
        "--patch", default="work/patches/local_adjustment.json"
    )

    replay = subparsers.add_parser("replay", help="按配方编号与种子完整回放")
    replay.add_argument("--db", default="work/output/glaze_lab.sqlite3")
    replay.add_argument("--recipe-id", required=True)
    replay.add_argument("--seed", required=True, type=int)
    replay.add_argument("--frame-id", default=None)
    replay.add_argument("--output-dir", default="work/replay")

    audit = subparsers.add_parser("audit", help="独立复算直方图距离并核对哈希")
    audit.add_argument("--db", default="work/output/glaze_lab.sqlite3")
    audit.add_argument("--report", default=None)
    audit.add_argument("--tolerance", type=float, default=5e-4)

    verify = subparsers.add_parser(
        "verify", help="对基线输出执行独立指标审计、轨迹哈希与像素哈希核对"
    )
    verify.add_argument("--db", default="work/output/glaze_lab.sqlite3")
    verify.add_argument("--report", default=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        result = generate_baseline(args.work_dir, args.output_dir, args.seed)
        _print(result)
        return 0
    if args.command == "incremental":
        result = run_incremental(
            args.work_dir,
            args.base_output,
            args.output_dir,
            args.patch,
        )
        _print(result)
        return 0
    if args.command == "replay":
        result = replay_candidates(
            args.db,
            args.output_dir,
            args.recipe_id,
            args.seed,
            args.frame_id,
        )
        _print(result)
        return 0 if result["all_pixels_equal"] else 1
    if args.command == "audit":
        report = audit_output(
            args.db,
            args.report,
            tolerance=args.tolerance,
        )
        _print(
            {
                "all_match": report["all_match"],
                "frame_count": report["frame_count"],
                "max_absolute_metric_error": report["max_absolute_metric_error"],
                "tolerance": report["tolerance"],
            }
        )
        return 0 if report["all_match"] else 1
    if args.command == "verify":
        report = audit_output(
            args.db,
            args.report,
            tolerance=5e-4,
        )
        latest = None
        from .storage import Database

        db = Database(args.db)
        latest = db.latest_run()
        db.close()
        _print(
            {
                "audit_all_match": report["all_match"],
                "frame_count": report["frame_count"],
                "max_absolute_metric_error": report["max_absolute_metric_error"],
                "latest_run": latest["run_id"] if latest else None,
                "note": "审计同时核对生成图 SHA、像素 SHA、条件来源 SHA。",
            }
        )
        return 0 if report["all_match"] else 1
    parser.error("unknown command")
    return 2
