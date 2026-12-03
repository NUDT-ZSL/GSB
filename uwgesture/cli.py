"""命令行入口：generate / query / selftest。"""

from __future__ import annotations

import argparse
import json
import sys

from .config import GESTURES, RunConfig
from .errors import EXIT_OK, EXIT_VERIFY, InputError, report_input_error
from .generator import DEGRADE_KINDS
from .pipeline import run_pipeline
from .records import query_records
from .selftest import run_selftest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="uwgesture",
        description="离线水下手势合成视频生成与核验工具（本地固定种子，无外部服务）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="生成视频帧序列、关节记录与核验清单")
    gen.add_argument("--seed", type=int, required=True, help="固定整数种子")
    gen.add_argument("--frames", type=int, required=True, help="帧数")
    gen.add_argument("--width", type=int, required=True, help="分辨率宽")
    gen.add_argument("--height", type=int, required=True, help="分辨率高")
    gen.add_argument("--turbidity", type=float, required=True, help="浑浊度基线")
    gen.add_argument("--gesture", choices=GESTURES, default="", help="手势类别")
    gen.add_argument("--out", required=True, help="结果输出目录")
    gen.add_argument(
        "--degrade",
        choices=DEGRADE_KINDS,
        default=None,
        help="注入退化样本（供核验环节测试）",
    )

    qry = sub.add_parser("query", help="按手势/帧号/可见度检索记录并取出画面")
    qry.add_argument("--run", required=True, help="generate 产出的结果目录")
    qry.add_argument("--gesture", default=None, help="按手势类别过滤")
    qry.add_argument("--frame", type=int, default=None, help="按帧号过滤")
    qry.add_argument("--low-visibility", action="store_true", help="仅取可见度不足帧")
    qry.add_argument("--extract", default=None, help="把命中帧画面复制到该目录")

    st = sub.add_parser("selftest", help="运行验收自检")
    st.add_argument("--out", required=True, help="自检输出目录")
    st.add_argument("--seed", type=int, default=42)
    st.add_argument("--frames", type=int, default=24)
    return parser


def main(argv: list | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "generate":
            config = RunConfig(
                seed=args.seed,
                frames=args.frames,
                width=args.width,
                height=args.height,
                turbidity=args.turbidity,
                gesture=args.gesture,
            )
            result = run_pipeline(config, args.out, degrade=args.degrade)
            checklist = result["checklist"]
            summary = {
                "out": args.out,
                "gesture": checklist["gesture"],
                "frames": checklist["frames"],
                "checks": {
                    name: check["passed"] for name, check in checklist["checks"].items()
                },
                "visibility_insufficient_frames": checklist["checks"]["visibility"][
                    "insufficient_count"
                ],
                "deviation_alerts": checklist["checks"]["joint_deviation"][
                    "alert_count"
                ],
            }
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return EXIT_OK
        if args.command == "query":
            matched = query_records(
                args.run,
                gesture=args.gesture,
                frame=args.frame,
                low_visibility=args.low_visibility,
                extract_dir=args.extract,
            )
            print(json.dumps(matched, ensure_ascii=False, indent=2))
            print(f"# matched {len(matched)} records", file=sys.stderr)
            return EXIT_OK
        if args.command == "selftest":
            report = run_selftest(args.out, seed=args.seed, frames=args.frames)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return EXIT_OK if report["passed"] else EXIT_VERIFY
    except InputError as err:
        return report_input_error(err)
    return EXIT_OK
