"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import write_default_config
from .errors import ERROR_CODES, BusinessError
from .pipeline import run_analysis, run_full, run_generation


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="elevator-acoustic",
        description="离线电梯运行声事件分析、异响证据与核对报告",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("run", "generate", "analyze", "init-config"),
        default="run",
        help="run=生成并分析（默认）；generate=仅生成；analyze=分析已有录音；init-config=写默认配置",
    )
    parser.add_argument("--config", type=Path, help="场景/分析 JSON 配置")
    parser.add_argument("--templates", type=Path, help="独立参考事件模板 JSON")
    parser.add_argument("--output-root", type=Path, default=Path("."), help="输出工作区根目录")
    parser.add_argument("--audio", type=Path, help="analyze 模式的 WAV 录音")
    parser.add_argument("--truth", type=Path, help="analyze 模式的真值 JSON")
    parser.add_argument(
        "--expected-sample-rate",
        type=int,
        help="analyze 模式期望采样率，不符时返回 E_SAMPLE_RATE_MISMATCH",
    )
    parser.add_argument("--quiet", action="store_true", help="成功时只输出摘要文件路径")
    return parser


def _ensure_config(path: Path | None, output_root: Path, create_default: bool) -> Path | None:
    if path is not None:
        return path
    if not create_default:
        return None
    default_path = output_root / "configs" / "default.json"
    if not default_path.exists():
        write_default_config(default_path)
    return default_path


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init-config":
            target = args.config or args.output_root / "configs" / "default.json"
            write_default_config(target)
            print(str(target))
            return 0
        if args.command == "analyze":
            if args.audio is None or args.truth is None:
                raise BusinessError(
                    "E_INVALID_CONFIG", "analyze 模式必须提供 --audio 与 --truth"
                )
            result = run_analysis(
                audio_path=args.audio,
                truth_path=args.truth,
                output_root=args.output_root,
                templates_path=args.templates,
                config_path=args.config,
                expected_sample_rate=args.expected_sample_rate,
            )
        elif args.command == "generate":
            config_path = _ensure_config(args.config, args.output_root, True)
            result = run_generation(config_path, args.output_root)
        else:
            config_path = _ensure_config(args.config, args.output_root, True)
            result = run_full(
                config_path=config_path,
                output_root=args.output_root,
                templates_path=args.templates,
            )
    except BusinessError as exc:
        print(json.dumps(exc.as_dict(), ensure_ascii=False, sort_keys=True), file=sys.stderr)
        return ERROR_CODES[exc.code]
    if args.quiet:
        print(args.output_root.resolve() / "results" / "analysis_summary.json")
    else:
        if "summary" in result:
            summary = result["summary"]
            print(
                "OK "
                f"events={summary['event_count']} "
                f"impacts={summary['impact_event_count']} "
                f"noise={summary['primary_noise_tier']} "
                f"trusted={summary['trusted_scope_text']}"
            )
        else:
            print("OK")
        print(str(args.output_root.resolve() / "results"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
