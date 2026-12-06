"""CLI for deterministic corpus generation, processing and diagnostics."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import apply_overrides, load_config
from .errors import EXIT_DATA, EXIT_PARAMETER, BusinessError, config_error
from .generator import generate_dataset, write_default_config
from .pipeline import process_dataset


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oral-history",
        description="16-bit PCM 口述历史脉冲修复、字幕切分与质量账目工具",
    )
    parser.add_argument("--version", action="version", version="%(prog)s 1.0.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="按固定种子生成 PCM 访谈数据与配置")
    generate.add_argument("--out-dir", default="data", help="数据输出目录")
    generate.add_argument("--config-out", default="config/config.json", help="配置输出路径")
    generate.add_argument("--seed", type=int, default=20261206, help="固定数据种子")
    generate.add_argument("--files", type=int, default=3, help="生成的访谈录音数量")
    generate.add_argument("--sample-rate", type=int, default=16000, help="采样率")

    run = subparsers.add_parser("run", help="处理一批访谈录音")
    run.add_argument("--data-dir", default="data", help="录音、轮次记录与真值所在目录")
    run.add_argument("--config", default="config/config.json", help="配置 JSON 路径")
    run.add_argument("--output", default="artifacts/run", help="结果输出目录")
    run.add_argument("--previous", help="上一次 result.json，用于受影响轮次增量复用")
    run.add_argument("--verify-full", action="store_true", help="增量运行后与全量重算逐样本核对")
    run.add_argument("--recording", action="append", default=None, help="只处理指定录音，可重复")
    run.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="覆盖任意配置项，例如 detector.energy_ratio_threshold=6.0",
    )
    run.add_argument("--threshold", type=float, help="覆盖 detector.energy_ratio_threshold")
    run.add_argument("--zcr", type=float, help="覆盖 detector.zero_crossing_density_threshold")
    run.add_argument("--peak-floor", type=int, help="覆盖 detector.min_peak_amplitude")
    run.add_argument("--interp-context", type=int, help="覆盖 repair.interpolation_context_samples")
    run.add_argument("--prediction-order", type=int, help="覆盖 repair.prediction_order")
    run.add_argument("--prediction-context", type=int, help="覆盖 repair.prediction_context_samples")
    run.add_argument("--quiet", action="store_true", help="只输出保存路径与退出码")

    diagnose = subparsers.add_parser("diagnose", help="读取既有结果并确认诊断视图位置")
    diagnose.add_argument("--result", default="artifacts/run/result.json", help="result.json 路径")
    return parser


def _load_previous(path: str | None) -> tuple[dict[str, Any] | None, Path | None]:
    if not path:
        return None, None
    result_path = Path(path)
    if not result_path.exists():
        raise config_error("上一次结果文件不存在", path=str(result_path))
    try:
        payload = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise config_error(f"无法读取上一次结果: {exc}", path=str(result_path)) from exc
    if not isinstance(payload, dict) or "files" not in payload:
        raise config_error("上一次结果文件缺少 files 数组", path=str(result_path))
    return payload, result_path


def _override_list(args: argparse.Namespace) -> list[str]:
    overrides = list(args.set)
    if args.threshold is not None:
        overrides.append(f"detector.energy_ratio_threshold={args.threshold}")
    if args.zcr is not None:
        overrides.append(f"detector.zero_crossing_density_threshold={args.zcr}")
    if args.peak_floor is not None:
        overrides.append(f"detector.min_peak_amplitude={args.peak_floor}")
    if args.interp_context is not None:
        overrides.append(f"repair.interpolation_context_samples={args.interp_context}")
    if args.prediction_order is not None:
        overrides.append(f"repair.prediction_order={args.prediction_order}")
    if args.prediction_context is not None:
        overrides.append(f"repair.prediction_context_samples={args.prediction_context}")
    return overrides


def _print_run_summary(state: dict[str, Any], *, quiet: bool) -> None:
    summary = state.get("summary", {})
    output = state.get("output_dir", "")
    if quiet:
        print(output)
        return
    print("口述历史处理完成")
    print(
        f"文件: {summary.get('file_count', 0)} "
        f"(ok={summary.get('ok_files', 0)}, partial={summary.get('partial_files', 0)}, "
        f"failed={summary.get('failed_files', 0)})"
    )
    print(
        f"轮次: processed={summary.get('rounds_processed', 0)}, "
        f"reused={summary.get('rounds_reused', 0)}, recomputed={summary.get('rounds_recomputed', 0)}, "
        f"failed={summary.get('failed_rounds', 0)}"
    )
    print(
        f"脉冲: truth={summary.get('truth_pulses', 0)}, hit={summary.get('pulse_hits', 0)}, "
        f"miss={summary.get('pulse_misses', 0)}, false_alarm={summary.get('pulse_false_alarms', 0)}"
    )
    print(
        f"字幕: generated={summary.get('cues_generated', 0)}, "
        f"missing={summary.get('cue_missing', 0)}, extra={summary.get('cue_extra', 0)}"
    )
    consistency_total = (
        summary.get("consistency_confirmed", 0) + summary.get("consistency_failed", 0)
    )
    if consistency_total:
        print(
            f"增量/全量一致性: 一致 {summary.get('consistency_confirmed', 0)}, "
            f"不一致 {summary.get('consistency_failed', 0)}"
        )
    print(f"结果: {Path(output) / 'result.json'}")
    print(f"摘要: {Path(output) / 'summary.txt'}")
    print(f"诊断: {Path(output) / 'diagnostics' / 'index.html'}")
    print(f"退出码: {state.get('exit_code', 0)}")


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "generate":
            config = write_default_config(args.config_out)
            manifest = generate_dataset(
                args.out_dir,
                seed=args.seed,
                file_count=args.files,
                sample_rate=args.sample_rate,
            )
            print(
                f"已生成 {manifest['file_count']} 个录音到 {args.out_dir}，"
                f"配置写入 {args.config_out}"
            )
            return 0
        if args.command == "run":
            config = load_config(args.config)
            overrides = _override_list(args)
            if overrides:
                config = apply_overrides(config, overrides)
            previous, previous_path = _load_previous(args.previous)
            state = process_dataset(
                args.data_dir,
                config,
                args.output,
                previous_result=previous,
                previous_result_path=previous_path,
                verify_full=bool(args.verify_full),
                explicit_recordings=args.recording,
            )
            _print_run_summary(state, quiet=args.quiet)
            return int(state.get("exit_code", 0))
        if args.command == "diagnose":
            result_path = Path(args.result)
            if not result_path.exists():
                raise config_error("结果文件不存在", path=str(result_path))
            payload = json.loads(result_path.read_text(encoding="utf-8"))
            index = result_path.parent / "diagnostics" / "index.html"
            if not index.exists():
                raise config_error(
                    "结果中没有可用的诊断索引，请重新运行 run",
                    path=str(index),
                )
            print(f"逐轮诊断索引: {index}")
            diagnostics_data = result_path.parent / "diagnostics" / "diagnostics.json"
            if diagnostics_data.exists():
                print(f"诊断数据: {diagnostics_data}")
            print(f"轮次视图数: {payload.get('diagnostics', {}).get('round_count', 0)}")
            return 0
    except BusinessError as exc:
        print(json.dumps({"error": exc.as_dict()}, ensure_ascii=False, indent=2), file=sys.stderr)
        return exc.exit_code
    except (ValueError, ArithmeticError) as exc:
        error = config_error(str(exc))
        print(json.dumps({"error": error.as_dict()}, ensure_ascii=False, indent=2), file=sys.stderr)
        return EXIT_PARAMETER
    return EXIT_DATA


if __name__ == "__main__":
    raise SystemExit(main())
