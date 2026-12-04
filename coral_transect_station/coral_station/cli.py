"""命令行入口：生成样本、运行流水线、执行验收核验。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import Config
from .generate import generate_project
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="coral-station",
        description="珊瑚测线样方分档校色、羽化拼接与接缝核验处理台")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="按固定种子生成样本文件")
    gen.add_argument("project_dir", help="项目目录")
    gen.add_argument("--seed", type=int, default=Config.seed)

    run = sub.add_parser("run", help="运行校色-拼接-核验流水线（默认增量）")
    run.add_argument("project_dir")
    run.add_argument("--full", action="store_true", help="忽略缓存，从零全量重算")
    run.add_argument("--bin-filter", type=int, default=None,
                     help="诊断视图仅显示该档位相关内容")
    run.add_argument("--grade-filter", choices=["pass", "watch", "fail"],
                     default=None, help="诊断视图仅显示该分级接缝")

    verify = sub.add_parser("verify", help="对照造数真值执行验收核验")
    verify.add_argument("project_dir")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    project_dir = Path(args.project_dir)
    if args.command == "generate":
        cfg = Config(seed=args.seed)
        paths = generate_project(project_dir, cfg)
        print(f"generated sample project at {paths.root}")
        print(f"raw quadrats: {len(list(paths.raw_dir.glob('*.png')))}")
        return 0

    if args.command == "run":
        cfg = Config()
        summary = run_pipeline(project_dir, cfg, full_rebuild=args.full,
                               bin_filter=args.bin_filter,
                               grade_filter=args.grade_filter)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    if args.command == "verify":
        from .acceptance import run_acceptance

        result = run_acceptance(project_dir)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["passed"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
