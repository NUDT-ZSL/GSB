"""命令行入口：dental-archive run --config configs/example.json。"""

from __future__ import annotations

import argparse
import json
import sys

from .errors import ArchiveError
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dental-archive",
        description="口腔修复影像确定性归档与压缩失真评估流水线")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="按配置一次产出归档影像与全部报告")
    run.add_argument("--config", help="JSON 配置文件路径；缺省使用内置默认配置")
    run.add_argument("--seed", type=int, help="覆盖配置中的随机种子")
    run.add_argument("--output-dir", help="覆盖配置中的输出目录")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    overrides = {}
    if args.seed is not None:
        overrides["seed"] = args.seed
    if args.output_dir:
        overrides["output_dir"] = args.output_dir
    try:
        summary = run_pipeline(args.config, overrides or None)
    except ArchiveError as exc:
        print(json.dumps({"ok": False, "error_code": exc.code,
                          "message": exc.message}, ensure_ascii=False),
              file=sys.stderr)
        return exc.exit_code
    print(json.dumps({"ok": True, **summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
