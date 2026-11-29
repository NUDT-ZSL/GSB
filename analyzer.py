#!/usr/bin/env python3
"""Command-line entry point for the paired instrument acoustic analyzer."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from music_analyzer import AnalysisError, load_archive, run_analysis


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "分析民族乐器录音批次，输出逐音符特征、改良前后偏移、归因与增量归档。"
        )
    )
    parser.add_argument("batch", nargs="?", help="批次目录")
    parser.add_argument("output", nargs="?", help="档案根目录（默认 archives）")
    parser.add_argument("--batch", dest="batch_option", help="批次目录")
    parser.add_argument(
        "--output",
        "--output-dir",
        "--archive-root",
        dest="output_option",
        default=None,
        help="档案根目录",
    )
    parser.add_argument("--config", help="可选的 JSON 参数覆盖文件")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--incremental",
        action="store_true",
        help="复用依赖指纹未变化的音符与配对（默认）",
    )
    mode.add_argument(
        "--full",
        "--force-full",
        action="store_true",
        help="忽略已有缓存并全量重算",
    )
    parser.add_argument(
        "--show-archive",
        metavar="ARCHIVE",
        help="读取并打印已有批次档案",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="成功时只输出一行批次状态",
    )
    return parser


def _print_json(payload: object, quiet: bool = False) -> None:
    if quiet and isinstance(payload, dict):
        print(
            json.dumps(
                {
                    "batch_id": payload.get("batch_id"),
                    "status": payload.get("status"),
                    "archive_dir": payload.get("archive_dir"),
                    "analyzed_note_count": payload.get("analyzed_note_count"),
                    "valid_pair_count": payload.get("valid_pair_count"),
                    "error_count": payload.get("error_count"),
                },
                ensure_ascii=False,
            )
        )
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.show_archive:
            payload = load_archive(args.show_archive)
            _print_json(payload, args.quiet)
            return 0

        batch = args.batch_option or args.batch
        if not batch:
            parser.error("必须提供批次目录（位置参数或 --batch）")
        output = args.output_option or args.output or "archives"
        result = run_analysis(
            Path(batch),
            Path(output),
            args.config,
            incremental=not args.full,
            force_full=args.full,
        )
        _print_json(result, args.quiet)
        return 0
    except AnalysisError as exc:
        print(f"分析失败: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("分析已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
