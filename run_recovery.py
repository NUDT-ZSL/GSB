#!/usr/bin/env python3
"""命令行入口：固定种子样本生成与恢复流水线离线复算。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from recovery import pipeline
from recovery.generator import generate


def main(argv=None):
    parser = argparse.ArgumentParser(description="潜航分片恢复离线复算工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    gen = sub.add_parser("generate", help="生成固定种子样本")
    gen.add_argument("--seed", type=int, required=True)
    gen.add_argument("--scenario", default="normal",
                     choices=["normal", "cycle", "boundary", "corrupt"])
    gen.add_argument("--out", required=True)

    run = sub.add_parser("run", help="执行恢复复算流水线")
    run.add_argument("--sample", required=True)
    run.add_argument("--db", required=True)
    run.add_argument("--resume", action="store_true")
    run.add_argument("--stop-after", type=int, default=None,
                     help="模拟执行 N 步后中断")
    run.add_argument("--report", default=None, help="报告输出路径")

    args = parser.parse_args(argv)
    if args.cmd == "generate":
        generate(args.seed, args.out, args.scenario)
        print(f"样本已生成: {args.out}")
        return 0
    report = pipeline.run(args.sample, args.db,
                          resume=args.resume, stop_after=args.stop_after)
    text = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
    if args.report:
        Path(args.report).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
